#include "sema.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <set>
#include <sstream>
#include <utility>

namespace qwan::compiler::frontend {

// ---- Value / Shape / TypeInfo formatting ---------------------------------

std::string Dim::toString() const {
    switch (kind) {
        case Kind::Literal: return std::to_string(value);
        case Kind::Symbol: return symbol;
        case Kind::Unknown: return "?";
    }
    return "?";
}

std::string ShapeInfo::toString() const {
    if (!known) return "<unknown>";
    if (isScalar) return "[]";
    std::ostringstream out;
    out << '[';
    for (std::size_t i = 0; i < dims.size(); ++i) {
        if (i) out << ", ";
        out << dims[i].toString();
    }
    out << ']';
    return out.str();
}

bool ShapeInfo::sameAs(const ShapeInfo& o) const {
    if (known != o.known) return false;
    if (!known) return true;
    if (isScalar != o.isScalar) return false;
    if (dims.size() != o.dims.size()) return false;
    for (std::size_t i = 0; i < dims.size(); ++i) {
        if (!dims[i].equals(o.dims[i])) return false;
    }
    return true;
}

std::int64_t Value::asInt(std::int64_t fallback) const {
    if (kind == Kind::Int) return intValue;
    if (kind == Kind::Float) return static_cast<std::int64_t>(floatValue);
    if (kind == Kind::Bool) return boolValue ? 1 : 0;
    return fallback;
}

double Value::asFloat(double fallback) const {
    if (kind == Kind::Float) return floatValue;
    if (kind == Kind::Int) return static_cast<double>(intValue);
    if (kind == Kind::Bool) return boolValue ? 1.0 : 0.0;
    return fallback;
}

bool Value::asBool(bool fallback) const {
    if (kind == Kind::Bool) return boolValue;
    if (kind == Kind::Int) return intValue != 0;
    return fallback;
}

std::string Value::toString() const {
    switch (kind) {
        case Kind::Invalid: return "<invalid>";
        case Kind::Int: return std::to_string(intValue);
        case Kind::Float: {
            std::ostringstream out;
            out << floatValue;
            return out.str();
        }
        case Kind::Bool: return boolValue ? "true" : "false";
        case Kind::String: return stringValue;
        case Kind::Null: return "null";
        case Kind::Shape: return shape.toString();
        case Kind::Identifier: return stringValue;
        case Kind::Raw: return stringValue;
        case Kind::List: {
            std::ostringstream out;
            out << '[';
            for (std::size_t i = 0; i < list.size(); ++i) {
                if (i) out << ", ";
                out << list[i].toString();
            }
            out << ']';
            return out.str();
        }
    }
    return "<invalid>";
}

std::string TypeInfo::toString() const {
    switch (kind) {
        case Kind::Unknown: return "<unknown>";
        case Kind::Error: return "<error>";
        case Kind::Any: return "any";
        case Kind::Int: return "int";
        case Kind::Float: return "float";
        case Kind::Bool: return "bool";
        case Kind::String: return "string";
        case Kind::Null: return "null";
        case Kind::Tensor:
            return std::string("tensor") + shape.toString() +
                   (name.empty() ? std::string() : "<" + name + ">");
        case Kind::Shape: return "shape" + shape.toString();
        case Kind::List: {
            if (elements.empty()) return "list";
            return "list<" + elements[0].toString() + ">";
        }
        case Kind::Tuple: {
            std::string s = "(";
            for (std::size_t i = 0; i < elements.size(); ++i) {
                if (i) s += ", ";
                s += elements[i].toString();
            }
            s += ")";
            return s;
        }
        case Kind::Function: return "function";
        case Kind::Namespace: return "namespace";
    }
    return "<unknown>";
}

// ---- SymbolTable ----------------------------------------------------------

SymbolTable::SymbolTable() { scopes_.push_back(Scope{"global", {}}); }

void SymbolTable::pushScope(const std::string& label) {
    scopes_.push_back(Scope{label, {}});
}

void SymbolTable::popScope() {
    if (scopes_.size() > 1) scopes_.pop_back();
}

const std::string& SymbolTable::scopeLabel(std::size_t index) const {
    static const std::string empty;
    if (index >= scopes_.size()) return empty;
    return scopes_[index].label;
}

bool SymbolTable::define(const Symbol& symbol) {
    if (scopes_.empty()) return false;
    Scope& scope = scopes_.back();
    if (scope.symbols.find(symbol.name) != scope.symbols.end()) return false;
    scope.symbols.emplace(symbol.name, symbol);
    return true;
}

bool SymbolTable::updateLocal(const Symbol& symbol) {
    if (scopes_.empty()) return false;
    Scope& scope = scopes_.back();
    auto it = scope.symbols.find(symbol.name);
    if (it == scope.symbols.end()) return false;
    it->second = symbol;
    return true;
}

const Symbol* SymbolTable::lookupLocal(const std::string& name) const {
    if (scopes_.empty()) return nullptr;
    const Scope& scope = scopes_.back();
    auto it = scope.symbols.find(name);
    if (it == scope.symbols.end()) return nullptr;
    return &it->second;
}

const Symbol* SymbolTable::lookup(const std::string& name) const {
    for (std::size_t i = scopes_.size(); i > 0; --i) {
        const Scope& scope = scopes_[i - 1];
        auto it = scope.symbols.find(name);
        if (it != scope.symbols.end()) return &it->second;
    }
    return nullptr;
}

std::vector<Symbol> SymbolTable::globalSymbols() const {
    std::vector<Symbol> out;
    if (scopes_.empty()) return out;
    for (const auto& kv : scopes_.front().symbols) out.push_back(kv.second);
    return out;
}

// ---- helpers --------------------------------------------------------------

namespace {

std::string lowerString(std::string s) {
    for (char& c : s) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return s;
}

bool isKnownDType(const std::string& raw, std::string* normalized = nullptr) {
    static const std::set<std::string> dtypes = {
        "f32", "f16", "bf16", "fp32", "fp16", "f64", "fp64",
        "i8", "i16", "i32", "i64", "int8", "int16", "int32", "int64",
        "u8", "u16", "u32", "u64", "uint8", "uint16", "uint32", "uint64",
        "i4", "i2", "u4", "q4", "q8", "tri", "ternary", "bool"};
    std::string low = lowerString(raw);
    if (dtypes.find(low) == dtypes.end()) return false;
    if (normalized) *normalized = low;
    return true;
}

bool isScalarTypeName(const std::string& raw) {
    std::string low = lowerString(raw);
    return low == "int" || low == "float" || low == "bool" || low == "string" ||
           low == "scalar";
}

// Numeric suffixes: 120d (dimension marker), 4k, 2m, 1g, 4ki, 2mi, 1gi,
// plus kb/mb/gb and kib/mib/gib aliases.
struct SuffixInfo {
    bool ok = true;
    bool dimension = false;
    std::int64_t intScale = 1;
    double floatScale = 1.0;
    std::string error;
};

SuffixInfo interpretSuffix(const std::string& suffix) {
    SuffixInfo info;
    if (suffix.empty()) return info;
    if (suffix == "d") {
        info.dimension = true;
        return info;
    }
    struct Entry {
        const char* name;
        std::int64_t scale;
    };
    static const Entry entries[] = {
        {"k", 1000LL},       {"K", 1000LL},
        {"m", 1000000LL},    {"M", 1000000LL},
        {"g", 1000000000LL}, {"G", 1000000000LL},
        {"kb", 1000LL},      {"KB", 1000LL},
        {"mb", 1000000LL},   {"MB", 1000000LL},
        {"gb", 1000000000LL},{"GB", 1000000000LL},
        {"ki", 1024LL},      {"Ki", 1024LL},      {"KI", 1024LL},
        {"kib", 1024LL},     {"KiB", 1024LL},     {"KIB", 1024LL},
        {"mi", 1048576LL},   {"Mi", 1048576LL},   {"MI", 1048576LL},
        {"mib", 1048576LL},  {"MiB", 1048576LL},  {"MIB", 1048576LL},
        {"gi", 1073741824LL},{"Gi", 1073741824LL},{"GI", 1073741824LL},
        {"gib", 1073741824LL},{"GiB", 1073741824LL},{"GIB", 1073741824LL},
    };
    for (const Entry& e : entries) {
        if (suffix == e.name) {
            info.intScale = e.scale;
            info.floatScale = static_cast<double>(e.scale);
            return info;
        }
    }
    info.ok = false;
    info.error = "unknown numeric suffix '" + suffix + "'";
    return info;
}

bool scaleIntegerLiteral(std::int64_t base, const std::string& suffix,
                         std::int64_t& out, std::string& error) {
    SuffixInfo si = interpretSuffix(suffix);
    if (!si.ok) {
        error = si.error;
        return false;
    }
    if (si.intScale == 1) {
        out = base;
        return true;
    }
    const std::int64_t maxv = std::numeric_limits<std::int64_t>::max();
    const std::int64_t minv = std::numeric_limits<std::int64_t>::min();
    if (base > 0 && base > maxv / si.intScale) {
        error = "integer literal with suffix '" + suffix + "' overflows 64 bits";
        return false;
    }
    if (base < 0 && base < minv / si.intScale) {
        error = "integer literal with suffix '" + suffix + "' overflows 64 bits";
        return false;
    }
    out = base * si.intScale;
    return true;
}

bool scaleFloatLiteral(double base, const std::string& suffix, double& out,
                       std::string& error) {
    SuffixInfo si = interpretSuffix(suffix);
    if (!si.ok) {
        error = si.error;
        return false;
    }
    if (si.dimension) {
        error = "dimension suffix 'd' cannot be used on a floating point literal";
        return false;
    }
    out = base * si.floatScale;
    return true;
}

std::string describeExpr(const Expr& e) {
    switch (e.kind) {
        case Expr::Kind::Error: return "<error>";
        case Expr::Kind::IntLit: return e.text.empty() ? std::to_string(e.intValue) : e.text;
        case Expr::Kind::FloatLit: return e.text.empty() ? std::to_string(e.floatValue) : e.text;
        case Expr::Kind::BoolLit: return e.boolValue ? "true" : "false";
        case Expr::Kind::StringLit: return "\"" + e.stringValue + "\"";
        case Expr::Kind::NullLit: return "null";
        case Expr::Kind::Ident: return e.name;
        case Expr::Kind::Member:
            return (e.base ? describeExpr(*e.base) : std::string("?")) + "." + e.name;
        case Expr::Kind::Unary:
            return std::string(unaryOpName(e.unaryOp)) +
                   (e.lhs ? describeExpr(*e.lhs) : std::string("?"));
        case Expr::Kind::Binary:
            return "(" + (e.lhs ? describeExpr(*e.lhs) : std::string("?")) + " " +
                   binaryOpName(e.binaryOp) + " " +
                   (e.rhs ? describeExpr(*e.rhs) : std::string("?")) + ")";
        case Expr::Kind::Conditional:
            return "(" + (e.lhs ? describeExpr(*e.lhs) : std::string("?")) + " ? " +
                   (e.rhs ? describeExpr(*e.rhs) : std::string("?")) + " : " +
                   (e.third ? describeExpr(*e.third) : std::string("?")) + ")";
        case Expr::Kind::Call: {
            std::string s = e.base ? describeExpr(*e.base) : std::string("?");
            s += "(";
            for (std::size_t i = 0; i < e.args.size(); ++i) {
                if (i) s += ", ";
                if (!e.args[i].name.empty()) s += e.args[i].name + "=";
                s += e.args[i].value ? describeExpr(*e.args[i].value) : "?";
            }
            s += ")";
            return s;
        }
        case Expr::Kind::Index:
            return (e.base ? describeExpr(*e.base) : std::string("?")) + "[" +
                   (e.index ? describeExpr(*e.index) : std::string("?")) + "]";
        case Expr::Kind::Tuple: {
            std::string s = "(";
            for (std::size_t i = 0; i < e.elements.size(); ++i) {
                if (i) s += ", ";
                if (e.elements[i]) s += describeExpr(*e.elements[i]);
            }
            s += ")";
            return s;
        }
        case Expr::Kind::List: {
            std::string s = "[";
            for (std::size_t i = 0; i < e.elements.size(); ++i) {
                if (i) s += ", ";
                if (e.elements[i]) s += describeExpr(*e.elements[i]);
            }
            s += "]";
            return s;
        }
        case Expr::Kind::Shape: {
            std::string s = "shape[";
            for (std::size_t i = 0; i < e.elements.size(); ++i) {
                if (i) s += ", ";
                if (e.elements[i]) s += describeExpr(*e.elements[i]);
            }
            s += "]";
            return s;
        }
    }
    return "<expr>";
}

bool broadcastDim(const Dim& a, const Dim& b, Dim& out, bool& compatible) {
    compatible = true;
    if (a.kind == Dim::Kind::Unknown || b.kind == Dim::Kind::Unknown) {
        out = Dim::unknown();
        return true;
    }
    if (a.kind == Dim::Kind::Literal && a.value == 1) {
        out = b;
        return true;
    }
    if (b.kind == Dim::Kind::Literal && b.value == 1) {
        out = a;
        return true;
    }
    if (a.kind == b.kind) {
        if (a.kind == Dim::Kind::Literal) {
            if (a.value == b.value) {
                out = a;
                return true;
            }
            compatible = false;
            return false;
        }
        if (a.symbol == b.symbol) {
            out = a;
            return true;
        }
        compatible = false;
        return false;
    }
    // One literal (non-1) and one symbol: keep unknown.
    out = Dim::unknown();
    return true;
}

bool broadcastShapes(const ShapeInfo& a, const ShapeInfo& b, ShapeInfo& out) {
    if (!a.known || !b.known) {
        out = ShapeInfo::unknown();
        return true;
    }
    if (a.isScalar) {
        out = b;
        return true;
    }
    if (b.isScalar) {
        out = a;
        return true;
    }
    std::size_t rank = std::max(a.dims.size(), b.dims.size());
    out = ShapeInfo{};
    out.known = true;
    out.isScalar = (rank == 0);
    out.dims.resize(rank, Dim::unknown());
    for (std::size_t i = 0; i < rank; ++i) {
        const Dim& da = i < rank - a.dims.size()
                            ? Dim::literal(1)
                            : a.dims[i - (rank - a.dims.size())];
        const Dim& db = i < rank - b.dims.size()
                            ? Dim::literal(1)
                            : b.dims[i - (rank - b.dims.size())];
        bool compatible = true;
        Dim merged;
        broadcastDim(da, db, merged, compatible);
        if (!compatible) return false;
        out.dims[i] = merged;
    }
    return true;
}

bool isNumericKind(TypeInfo::Kind k) {
    return k == TypeInfo::Kind::Int || k == TypeInfo::Kind::Float;
}

TypeInfo promoteNumeric(const TypeInfo& a, const TypeInfo& b) {
    if (a.kind == TypeInfo::Kind::Error || b.kind == TypeInfo::Kind::Error) {
        return TypeInfo::error();
    }
    if (a.kind == TypeInfo::Kind::Unknown || b.kind == TypeInfo::Kind::Unknown) {
        return TypeInfo::unknown();
    }
    if (a.kind == TypeInfo::Kind::Float || b.kind == TypeInfo::Kind::Float) {
        return TypeInfo::primitive(TypeInfo::Kind::Float);
    }
    return TypeInfo::primitive(TypeInfo::Kind::Int);
}

TypeInfo tensorType() { return TypeInfo::tensor(); }
TypeInfo intType() { return TypeInfo::primitive(TypeInfo::Kind::Int); }
TypeInfo floatType() { return TypeInfo::primitive(TypeInfo::Kind::Float); }
TypeInfo boolType() { return TypeInfo::primitive(TypeInfo::Kind::Bool); }
TypeInfo stringType() { return TypeInfo::primitive(TypeInfo::Kind::String); }

std::string joinAllowed(const std::vector<std::string>& values) {
    std::string s;
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i) s += ", ";
        s += "'" + values[i] + "'";
    }
    return s;
}

bool valueInAllowed(const std::string& value,
                    const std::vector<std::string>& allowed,
                    const std::string& context, DiagnosticBag& diags,
                    const Span& span) {
    if (allowed.empty()) return true;
    if (std::find(allowed.begin(), allowed.end(), value) != allowed.end()) {
        return true;
    }
    diags.error("SEMA009",
                context + " must be one of " + joinAllowed(allowed) +
                    ", found '" + value + "'",
                span);
    return false;
}

// ---- built-in registries --------------------------------------------------

OpParamInfo makeParam(std::string name, TypeInfo type, bool optional = false) {
    OpParamInfo p;
    p.name = std::move(name);
    p.type = std::move(type);
    p.optional = optional;
    return p;
}

OpAttributeInfo makeAttr(std::string name, TypeInfo type, bool required,
                         bool hasDefault = false, Value def = Value{},
                         std::vector<std::string> allowed = {}) {
    OpAttributeInfo a;
    a.name = std::move(name);
    a.type = std::move(type);
    a.required = required;
    a.hasDefault = hasDefault;
    a.defaultValue = std::move(def);
    a.allowed = std::move(allowed);
    return a;
}

OpSignature makeOp(const std::string& name, std::vector<OpParamInfo> params,
                   int minArgs, int maxArgs, ShapeRule rule,
                   std::vector<OpAttributeInfo> attrs = {},
                   bool variadic = false) {
    OpSignature s;
    s.name = name;
    s.params = std::move(params);
    s.minArgs = minArgs;
    s.maxArgs = maxArgs;
    s.variadic = variadic;
    s.attributes = std::move(attrs);
    s.returnType = TypeInfo::tensor();
    s.shapeRule = rule;
    s.builtin = true;
    return s;
}

std::map<std::string, OpSignature> buildBuiltinOps() {
    std::map<std::string, OpSignature> m;

    auto add = [&](OpSignature sig) {
        std::string name = sig.name;
        m.emplace(std::move(name), std::move(sig));
    };

    add(makeOp("identity", {makeParam("x", tensorType())}, 1, 1,
               ShapeRule::SameAsFirst));
    add(makeOp("matmul",
               {makeParam("a", tensorType()), makeParam("b", tensorType())}, 2,
               2, ShapeRule::MatMul,
               {makeAttr("transpose_a", boolType(), false, true,
                         Value::makeBool(false)),
                makeAttr("transpose_b", boolType(), false, true,
                         Value::makeBool(false))}));
    add(makeOp("linear",
               {makeParam("x", tensorType()), makeParam("weight", tensorType()),
                makeParam("bias", tensorType(), true)},
               2, 3, ShapeRule::Linear,
               {makeAttr("axis", intType(), false, true, Value::makeInt(-1))}));
    add(makeOp("embedding",
               {makeParam("ids", tensorType()),
                makeParam("weight", tensorType())},
               2, 2, ShapeRule::Embedding,
               {makeAttr("padding_idx", intType(), false, true,
                         Value::makeInt(-1))}));
    add(makeOp("layernorm",
               {makeParam("x", tensorType()),
                makeParam("weight", tensorType(), true),
                makeParam("bias", tensorType(), true)},
               1, 3, ShapeRule::SameAsFirst,
               {makeAttr("eps", floatType(), false, true,
                         Value::makeFloat(1e-5)),
                makeAttr("axis", intType(), false, true, Value::makeInt(-1))}));
    add(makeOp("rmsnorm",
               {makeParam("x", tensorType()),
                makeParam("weight", tensorType(), true)},
               1, 2, ShapeRule::SameAsFirst,
               {makeAttr("eps", floatType(), false, true,
                         Value::makeFloat(1e-5)),
                makeAttr("axis", intType(), false, true, Value::makeInt(-1))}));
    add(makeOp("softmax", {makeParam("x", tensorType())}, 1, 1,
               ShapeRule::SameAsFirst,
               {makeAttr("axis", intType(), false, true, Value::makeInt(-1)),
                makeAttr("temperature", floatType(), false, false)}));
    auto unary = [&](const std::string& name) {
        add(makeOp(name, {makeParam("x", tensorType())}, 1, 1,
                   ShapeRule::SameAsFirst));
    };
    unary("gelu");
    unary("silu");
    unary("relu");
    unary("tanh");
    unary("sigmoid");
    unary("exp");
    unary("log");
    unary("sqrt");
    unary("neg");
    unary("abs");
    unary("dropout");
    // Give dropout its common attributes.
    m["dropout"].attributes.push_back(
        makeAttr("p", floatType(), false, true, Value::makeFloat(0.1)));
    m["dropout"].attributes.back().hasMin = true;
    m["dropout"].attributes.back().minValue = 0.0;
    m["dropout"].attributes.back().hasMax = true;
    m["dropout"].attributes.back().maxValue = 1.0;
    m["dropout"].attributes.push_back(
        makeAttr("training", boolType(), false, true, Value::makeBool(true)));
    m["gelu"].attributes.push_back(makeAttr(
        "approximate", stringType(), false, true, Value::makeString("none"),
        {"none", "tanh"}));

    auto binary = [&](const std::string& name) {
        add(makeOp(name,
                   {makeParam("a", tensorType()), makeParam("b", tensorType())},
                   2, 2, ShapeRule::Broadcast));
    };
    binary("add");
    binary("sub");
    binary("mul");
    binary("div");
    binary("max");
    binary("min");
    binary("pow");

    {
        OpSignature attn = makeOp(
            "attention",
            {makeParam("q", tensorType()), makeParam("k", tensorType()),
             makeParam("v", tensorType()), makeParam("mask", tensorType(), true)},
            3, 4, ShapeRule::Attention);
        auto heads = makeAttr("heads", intType(), false, true,
                              Value::makeInt(1));
        heads.hasMin = true;
        heads.minValue = 1.0;
        attn.attributes.push_back(heads);
        attn.attributes.push_back(
            makeAttr("head_dim", intType(), false, false));
        attn.attributes.push_back(
            makeAttr("causal", boolType(), false, true, Value::makeBool(false)));
        attn.attributes.push_back(
            makeAttr("dropout", floatType(), false, true,
                     Value::makeFloat(0.0)));
        attn.attributes.push_back(
            makeAttr("scale", floatType(), false, false));
        add(attn);
    }
    {
        OpSignature rope = makeOp(
            "rope",
            {makeParam("q", tensorType()), makeParam("k", tensorType(), true)},
            1, 2, ShapeRule::SameAsFirst);
        rope.attributes.push_back(
            makeAttr("dim", intType(), false, true, Value::makeInt(0)));
        rope.attributes.push_back(makeAttr("base", floatType(), false, true,
                                           Value::makeFloat(10000.0)));
        rope.attributes.push_back(
            makeAttr("pos_offset", intType(), false, true, Value::makeInt(0)));
        add(rope);
    }
    {
        OpSignature reshape =
            makeOp("reshape", {makeParam("x", tensorType())}, 1, 1,
                   ShapeRule::ReshapeAttr);
        reshape.attributes.push_back(
            makeAttr("shape", TypeInfo::shapeType(), true));
        add(reshape);
    }
    {
        OpSignature tr = makeOp("transpose", {makeParam("x", tensorType())}, 1,
                                1, ShapeRule::Transpose);
        tr.attributes.push_back(
            makeAttr("dim0", intType(), false, true, Value::makeInt(0)));
        tr.attributes.push_back(
            makeAttr("dim1", intType(), false, true, Value::makeInt(1)));
        add(tr);
    }
    {
        OpSignature perm = makeOp("permute", {makeParam("x", tensorType())}, 1,
                                  1, ShapeRule::Permute);
        perm.attributes.push_back(
            makeAttr("dims", TypeInfo::list(intType()), true));
        add(perm);
    }
    {
        OpSignature flatten = makeOp("flatten", {makeParam("x", tensorType())},
                                     1, 1, ShapeRule::Unknown);
        flatten.attributes.push_back(
            makeAttr("start_dim", intType(), false, true, Value::makeInt(0)));
        flatten.attributes.push_back(
            makeAttr("end_dim", intType(), false, true, Value::makeInt(-1)));
        add(flatten);
    }
    {
        OpSignature concat = makeOp(
            "concat",
            {makeParam("a", tensorType()), makeParam("b", tensorType())}, 2,
            -1, ShapeRule::Concat,
            {makeAttr("axis", intType(), false, true, Value::makeInt(0))},
            true);
        add(concat);
    }
    {
        OpSignature slice = makeOp("slice", {makeParam("x", tensorType())}, 1,
                                   1, ShapeRule::Unknown);
        slice.attributes.push_back(
            makeAttr("axis", intType(), false, true, Value::makeInt(0)));
        slice.attributes.push_back(
            makeAttr("start", intType(), false, true, Value::makeInt(0)));
        slice.attributes.push_back(makeAttr("end", intType(), false, false));
        slice.attributes.push_back(
            makeAttr("step", intType(), false, true, Value::makeInt(1)));
        add(slice);
    }
    {
        auto makeReduce = [&](const std::string& name) {
            OpSignature red = makeOp(name, {makeParam("x", tensorType())}, 1,
                                     1, ShapeRule::Reduce);
            red.attributes.push_back(makeAttr("axis", intType(), false, false));
            red.attributes.push_back(makeAttr("keepdims", boolType(), false,
                                              true, Value::makeBool(false)));
            add(red);
        };
        makeReduce("reduce_sum");
        makeReduce("reduce_mean");
        makeReduce("reduce_max");
    }
    {
        OpSignature cast = makeOp("cast", {makeParam("x", tensorType())}, 1, 1,
                                  ShapeRule::Cast);
        cast.attributes.push_back(makeAttr(
            "dtype", stringType(), true, false, Value{},
            {"f32", "f16", "bf16", "i8", "i16", "i32", "i64", "u8", "u16",
             "u32", "u64", "bool", "ternary"}));
        add(cast);
    }
    {
        OpSignature ce = makeOp(
            "cross_entropy",
            {makeParam("logits", tensorType()),
             makeParam("targets", tensorType())},
            2, 2, ShapeRule::Scalar);
        ce.attributes.push_back(makeAttr(
            "reduction", stringType(), false, true, Value::makeString("mean"),
            {"mean", "sum", "none"}));
        ce.attributes.push_back(
            makeAttr("ignore_index", intType(), false, true,
                     Value::makeInt(-100)));
        add(ce);
    }
    {
        OpSignature mse = makeOp(
            "mse_loss",
            {makeParam("a", tensorType()), makeParam("b", tensorType())}, 2, 2,
            ShapeRule::Scalar);
        mse.attributes.push_back(makeAttr(
            "reduction", stringType(), false, true, Value::makeString("mean"),
            {"mean", "sum", "none"}));
        add(mse);
    }
    {
        OpSignature nll = makeOp("nll_loss",
                                 {makeParam("log_probs", tensorType()),
                                  makeParam("targets", tensorType())},
                                 2, 2, ShapeRule::Scalar);
        nll.attributes.push_back(makeAttr(
            "reduction", stringType(), false, true, Value::makeString("mean"),
            {"mean", "sum", "none"}));
        add(nll);
    }
    {
        OpSignature conv1d = makeOp(
            "conv1d",
            {makeParam("x", tensorType()), makeParam("weight", tensorType()),
             makeParam("bias", tensorType(), true)},
            2, 3, ShapeRule::Unknown);
        conv1d.attributes.push_back(
            makeAttr("stride", intType(), false, true, Value::makeInt(1)));
        conv1d.attributes.push_back(
            makeAttr("padding", intType(), false, true, Value::makeInt(0)));
        conv1d.attributes.push_back(
            makeAttr("dilation", intType(), false, true, Value::makeInt(1)));
        conv1d.attributes.push_back(
            makeAttr("groups", intType(), false, true, Value::makeInt(1)));
        add(conv1d);
    }
    {
        OpSignature conv2d = makeOp(
            "conv2d",
            {makeParam("x", tensorType()), makeParam("weight", tensorType()),
             makeParam("bias", tensorType(), true)},
            2, 3, ShapeRule::Unknown);
        conv2d.attributes.push_back(
            makeAttr("stride", intType(), false, true, Value::makeInt(1)));
        conv2d.attributes.push_back(
            makeAttr("padding", intType(), false, true, Value::makeInt(0)));
        conv2d.attributes.push_back(
            makeAttr("dilation", intType(), false, true, Value::makeInt(1)));
        conv2d.attributes.push_back(
            makeAttr("groups", intType(), false, true, Value::makeInt(1)));
        add(conv2d);
    }
    {
        OpSignature argmax = makeOp("argmax", {makeParam("x", tensorType())},
                                    1, 1, ShapeRule::Reduce);
        argmax.attributes.push_back(
            makeAttr("axis", intType(), false, true, Value::makeInt(-1)));
        argmax.attributes.push_back(makeAttr("keepdims", boolType(), false,
                                             true, Value::makeBool(false)));
        add(argmax);
    }
    {
        OpSignature gather = makeOp(
            "gather",
            {makeParam("x", tensorType()), makeParam("indices", tensorType())},
            2, 2, ShapeRule::Unknown,
            {makeAttr("axis", intType(), false, true, Value::makeInt(0))});
        add(gather);
    }
    return m;
}

} // namespace

const std::map<std::string, OpSignature>& builtinOpRegistry() {
    static const std::map<std::string, OpSignature> registry = buildBuiltinOps();
    return registry;
}

const std::map<std::string, TypeInfo>& builtinFunctionRegistry() {
    static const std::map<std::string, TypeInfo> registry = []() {
        std::map<std::string, TypeInfo> m;
        TypeInfo fn = TypeInfo::named(TypeInfo::Kind::Function, "builtin");
        const char* names[] = {"len",   "range", "min",  "max",   "abs",
                               "sqrt",  "exp",   "log",  "pow",   "clamp",
                               "int",   "float", "bool", "str",   "floor",
                               "ceil",  "round", "shape", "size"};
        for (const char* n : names) m.emplace(n, fn);
        return m;
    }();
    return registry;
}

// ---- SemanticAnalyzer -----------------------------------------------------

class SemanticAnalyzer {
public:
    SemanticAnalyzer(const Program& program, const SemanticOptions& options)
        : program_(program), options_(options) {
        result_.version = program.version;
        result_.hasModel = program.hasModel;
        result_.hasTrain = program.hasTrain;
    }

    CheckedModule run();

private:
    void error(const std::string& code, const std::string& message,
               const Span& span, const std::string& detail = {}) {
        result_.diagnostics.error(code, message, span, {}, detail);
    }
    void warning(const std::string& code, const std::string& message,
                 const Span& span, const std::string& detail = {}) {
        result_.diagnostics.warning(code, message, span, {}, detail);
    }

    void registerBuiltins();
    void registerImports();
    void registerModel();
    void registerUserOps();
    void declareTensorNames();
    void checkTensors();
    void checkTensor(const TensorDecl& decl);
    void checkGraphs();
    void checkGraph(const GraphDecl& decl);
    void checkTrain();
    void checkUnusedTensors();
    void checkStmt(const Stmt& stmt, bool inLoop);
    void checkStmtList(const std::vector<StmtPtr>& stmts, bool inLoop);

    TypeInfo typeFromTypeExpr(const TypeExpr& type, bool allowSymbolic,
                              const std::string& context, bool report);
    bool evalShapeDims(const std::vector<ExprPtr>& dims, ShapeInfo& out,
                       bool allowSymbolic, bool allowNegativeOne,
                       const std::string& context, bool report);
    bool evalDimExpr(const Expr& expr, Dim& out, bool allowSymbolic,
                     bool allowNegativeOne, const std::string& context,
                     bool report);
    bool evalShapeExpr(const Expr& expr, ShapeInfo& out, bool allowSymbolic,
                       bool allowNegativeOne, const std::string& context,
                       bool report);
    bool shapeFromAttrExpr(const Expr& expr, ShapeInfo& out,
                           bool allowNegativeOne, const std::string& context);
    bool tryEvalConst(const Expr& expr, Value& out, bool report);
    Value applyUnaryConst(UnaryOp op, const Value& v, bool& ok,
                          std::string& err);
    Value applyBinaryConst(BinaryOp op, const Value& a, const Value& b,
                           bool& ok, std::string& err);

    TypeInfo checkExpr(const Expr& expr);
    TypeInfo checkIdentExpr(const Expr& expr);
    TypeInfo checkMemberExpr(const Expr& expr);
    TypeInfo checkCallExpr(const Expr& expr);
    TypeInfo checkOpCall(const std::string& displayName,
                         const OpSignature& sig, const Expr& callExpr);
    TypeInfo checkBuiltinFunctionCall(const std::string& name,
                                      const Expr& callExpr);
    TypeInfo inferOpShape(const std::string& displayName,
                          const OpSignature& sig,
                          const std::vector<TypeInfo>& paramTypes,
                          const std::vector<TypeInfo>& extraTypes,
                          const std::map<std::string, Value>& attrs,
                          const Span& span);
    bool checkAttrValue(const Expr& expr, const OpAttributeInfo& spec,
                        Value& out, const std::string& context);
    bool expectBoolExpr(const Expr& expr, const std::string& context);
    bool assignable(const TypeInfo& target, const TypeInfo& value) const;
    bool validateInitExpr(const Expr& expr, std::string& description);
    void validateModelConfigEntry(const std::string& key, const Value& value,
                                  const Span& span);
    void validateTrainAttribute(const Attribute& attr, bool& sawDataset,
                                bool& sawEpochs, bool& sawBatchSize,
                                bool& sawLr, std::set<std::string>& seen);

    const Program& program_;
    SemanticOptions options_;
    CheckedModule result_;
    std::map<std::string, OpSignature> ops_;
    std::map<std::string, std::map<std::string, Symbol>> namespaceSymbols_;
    std::map<std::string, std::map<std::string, OpSignature>> namespaceOps_;
    std::set<std::string> importAliases_;
};

// ---- analysis utility methods --------------------------------------------

void SemanticAnalyzer::registerBuiltins() {
    ops_ = builtinOpRegistry();
}

bool syntaxVersionSupported(const std::string& v) {
    if (v.empty()) return false;
    // Accept 1, 1.x, 1.x.y.
    if (v[0] != '1') return false;
    if (v.size() == 1) return true;
    return v[1] == '.';
}

TypeInfo SemanticAnalyzer::typeFromTypeExpr(const TypeExpr& type,
                                            bool allowSymbolic,
                                            const std::string& context,
                                            bool report) {
    if (type.kind == TypeExpr::Kind::Shape) {
        ShapeInfo sh;
        if (!evalShapeDims(type.dims, sh, allowSymbolic, false, context,
                           report)) {
            sh = ShapeInfo::unknown();
        }
        std::string dtype;
        if (!type.name.empty()) {
            std::string norm;
            if (isKnownDType(type.name, &norm)) {
                dtype = norm;
            } else if (isScalarTypeName(type.name)) {
                dtype = lowerString(type.name);
            } else {
                if (report) {
                    error("SEMA013",
                          context + ": unknown dtype '" + type.name + "'",
                          type.span);
                }
                dtype = type.name;
            }
        }
        return TypeInfo::tensor(sh, dtype);
    }
    std::string low = lowerString(type.name);
    if (low == "int") return intType();
    if (low == "float") return floatType();
    if (low == "bool") return boolType();
    if (low == "string") return stringType();
    if (low == "scalar") return TypeInfo::tensor(ShapeInfo::scalar());
    if (low == "tensor" || low == "any") return TypeInfo::tensor();
    if (low == "shape") return TypeInfo::shapeType();
    if (low == "list") return TypeInfo::list(TypeInfo::unknown());
    if (low == "void" || low == "none") return TypeInfo::primitive(TypeInfo::Kind::Null);
    std::string norm;
    if (isKnownDType(type.name, &norm)) {
        return TypeInfo::tensor(ShapeInfo::unknown(), norm);
    }
    if (report) {
        error("SEMA013",
              context + ": unknown type or dtype '" + type.name + "'",
              type.span);
    }
    return TypeInfo::unknown();
}

bool SemanticAnalyzer::evalShapeDims(const std::vector<ExprPtr>& dims,
                                     ShapeInfo& out, bool allowSymbolic,
                                     bool allowNegativeOne,
                                     const std::string& context, bool report) {
    out = ShapeInfo{};
    out.known = true;
    out.isScalar = dims.empty();
    bool ok = true;
    for (const ExprPtr& d : dims) {
        if (!d) {
            out.dims.push_back(Dim::unknown());
            ok = false;
            continue;
        }
        Dim dim;
        if (!evalDimExpr(*d, dim, allowSymbolic, allowNegativeOne, context,
                         report)) {
            ok = false;
            dim = Dim::unknown();
        }
        out.dims.push_back(dim);
    }
    return ok;
}

bool SemanticAnalyzer::evalDimExpr(const Expr& expr, Dim& out,
                                   bool allowSymbolic, bool allowNegativeOne,
                                   const std::string& context, bool report) {
    auto fail = [&](const std::string& code, const std::string& msg) {
        if (report) error(code, msg, expr.span);
        out = Dim::unknown();
        return false;
    };
    auto checkLiteral = [&](std::int64_t v, const Span& span) -> bool {
        if (v <= 0 && !(allowNegativeOne && v == -1)) {
            if (report) {
                error("SEMA010",
                      context + ": dimension must be a positive integer" +
                          std::string(allowNegativeOne ? " or -1" : "") +
                          ", found " + std::to_string(v),
                      span);
            }
            return false;
        }
        return true;
    };

    switch (expr.kind) {
        case Expr::Kind::Error:
            out = Dim::unknown();
            return false;
        case Expr::Kind::IntLit: {
            std::int64_t scaled = 0;
            std::string err;
            if (!scaleIntegerLiteral(expr.intValue, expr.suffix, scaled, err)) {
                return fail("SEMA005", context + ": " + err);
            }
            if (!checkLiteral(scaled, expr.span)) {
                out = Dim::unknown();
                return false;
            }
            out = Dim::literal(scaled);
            return true;
        }
        case Expr::Kind::FloatLit:
            return fail("SEMA010",
                        context +
                            ": dimension must be an integer, found floating point literal");
        case Expr::Kind::Ident: {
            const Symbol* sym = result_.symbols.lookup(expr.name);
            if (sym) {
                if (sym->hasConstValue &&
                    sym->constValue.kind == Value::Kind::Int) {
                    std::int64_t v = sym->constValue.intValue;
                    if (!checkLiteral(v, expr.span)) {
                        out = Dim::unknown();
                        return false;
                    }
                    out = Dim::literal(v);
                    return true;
                }
                if (sym->hasConstValue) {
                    return fail("SEMA010",
                                context + ": '" + expr.name +
                                    "' is not an integer constant");
                }
                return fail("SEMA010",
                            context + ": '" + expr.name +
                                "' does not have a constant integer value");
            }
            if (allowSymbolic) {
                out = Dim::symbol(expr.name);
                return true;
            }
            return fail("SEMA003",
                        context + ": unresolved dimension '" + expr.name + "'");
        }
        case Expr::Kind::Unary: {
            if (!expr.lhs) return fail("SEMA010", context + ": malformed unary dimension");
            if (expr.unaryOp == UnaryOp::Pos) {
                return evalDimExpr(*expr.lhs, out, allowSymbolic,
                                   allowNegativeOne, context, report);
            }
            if (expr.unaryOp == UnaryOp::Neg) {
                if (allowNegativeOne && expr.lhs->kind == Expr::Kind::IntLit &&
                    expr.lhs->suffix.empty() && expr.lhs->intValue == 1) {
                    out = Dim::literal(-1);
                    return true;
                }
                Dim inner;
                if (!evalDimExpr(*expr.lhs, inner, allowSymbolic, false,
                                 context, report)) {
                    out = Dim::unknown();
                    return false;
                }
                if (inner.kind == Dim::Kind::Literal) {
                    std::int64_t v = -inner.value;
                    if (!checkLiteral(v, expr.span)) {
                        out = Dim::unknown();
                        return false;
                    }
                    out = Dim::literal(v);
                    return true;
                }
                if (inner.kind == Dim::Kind::Symbol && allowSymbolic) {
                    out = Dim::symbol("-" + inner.symbol);
                    return true;
                }
                return fail("SEMA010",
                            context + ": dimension expression is not constant");
            }
            return fail("SEMA010",
                        context + ": '!' is not valid in a dimension expression");
        }
        case Expr::Kind::Binary: {
            if (!expr.lhs || !expr.rhs) {
                return fail("SEMA010", context + ": malformed binary dimension");
            }
            Dim a;
            Dim b;
            if (!evalDimExpr(*expr.lhs, a, allowSymbolic, false, context,
                             report)) {
                out = Dim::unknown();
                return false;
            }
            if (!evalDimExpr(*expr.rhs, b, allowSymbolic, false, context,
                             report)) {
                out = Dim::unknown();
                return false;
            }
            if (a.kind == Dim::Kind::Literal && b.kind == Dim::Kind::Literal) {
                std::int64_t va = a.value;
                std::int64_t vb = b.value;
                std::int64_t result = 0;
                bool ok = true;
                switch (expr.binaryOp) {
                    case BinaryOp::Add: result = va + vb; break;
                    case BinaryOp::Sub: result = va - vb; break;
                    case BinaryOp::Mul: result = va * vb; break;
                    case BinaryOp::Div:
                        if (vb == 0) ok = false;
                        else result = va / vb;
                        break;
                    case BinaryOp::Mod:
                        if (vb == 0) ok = false;
                        else result = va % vb;
                        break;
                    default:
                        return fail("SEMA010",
                                    context +
                                        ": operator is not valid in a dimension expression");
                }
                if (!ok) {
                    return fail("SEMA005",
                                context + ": division by zero in dimension expression");
                }
                if (!checkLiteral(result, expr.span)) {
                    out = Dim::unknown();
                    return false;
                }
                out = Dim::literal(result);
                return true;
            }
            if (allowSymbolic) {
                out = Dim::symbol(describeExpr(expr));
                return true;
            }
            return fail("SEMA010",
                        context + ": dimension expression is not constant");
        }
        default:
            if (allowSymbolic) {
                out = Dim::symbol(describeExpr(expr));
                return true;
            }
            return fail("SEMA010",
                        context + ": dimension expression is not constant");
    }
}

bool SemanticAnalyzer::evalShapeExpr(const Expr& expr, ShapeInfo& out,
                                     bool allowSymbolic,
                                     bool allowNegativeOne,
                                     const std::string& context, bool report) {
    if (expr.kind == Expr::Kind::Shape || expr.kind == Expr::Kind::List) {
        return evalShapeDims(expr.elements, out, allowSymbolic,
                             allowNegativeOne, context, report);
    }
    if (expr.kind == Expr::Kind::Ident) {
        const Symbol* sym = result_.symbols.lookup(expr.name);
        if (sym && sym->hasConstValue &&
            sym->constValue.kind == Value::Kind::Shape) {
            out = sym->constValue.shape;
            return true;
        }
    }
    if (report) {
        error("SEMA009",
              context + ": expected a shape or list of dimensions", expr.span);
    }
    out = ShapeInfo::unknown();
    return false;
}

bool SemanticAnalyzer::shapeFromAttrExpr(const Expr& expr, ShapeInfo& out,
                                         bool allowNegativeOne,
                                         const std::string& context) {
    if (expr.kind == Expr::Kind::Shape || expr.kind == Expr::Kind::List ||
        expr.kind == Expr::Kind::Ident) {
        return evalShapeExpr(expr, out, true, allowNegativeOne, context, true);
    }
    error("SEMA009", context + ": expected a shape or list of dimensions",
          expr.span);
    out = ShapeInfo::unknown();
    return false;
}

// ---- constant evaluation --------------------------------------------------

Value SemanticAnalyzer::applyUnaryConst(UnaryOp op, const Value& v, bool& ok,
                                        std::string& err) {
    ok = true;
    switch (op) {
        case UnaryOp::Neg:
            if (v.kind == Value::Kind::Int) {
                if (v.intValue == std::numeric_limits<std::int64_t>::min()) {
                    ok = false;
                    err = "integer overflow in unary '-'";
                    return Value::invalid();
                }
                return Value::makeInt(-v.intValue);
            }
            if (v.kind == Value::Kind::Float) {
                return Value::makeFloat(-v.floatValue);
            }
            break;
        case UnaryOp::Pos:
            if (v.kind == Value::Kind::Int || v.kind == Value::Kind::Float) {
                return v;
            }
            break;
        case UnaryOp::Not:
            if (v.kind == Value::Kind::Bool) {
                return Value::makeBool(!v.boolValue);
            }
            break;
    }
    ok = false;
    err = "invalid operand type for unary operator '" +
          std::string(unaryOpName(op)) + "'";
    return Value::invalid();
}

Value SemanticAnalyzer::applyBinaryConst(BinaryOp op, const Value& a,
                                         const Value& b, bool& ok,
                                         std::string& err) {
    ok = true;
    auto isNum = [](const Value& v) {
        return v.kind == Value::Kind::Int || v.kind == Value::Kind::Float;
    };
    if (!a.valid() || !b.valid()) {
        ok = false;
        err = "invalid operand in constant expression";
        return Value::invalid();
    }
    switch (op) {
        case BinaryOp::Add:
            if (a.kind == Value::Kind::Int && b.kind == Value::Kind::Int) {
                std::int64_t maxv = std::numeric_limits<std::int64_t>::max();
                std::int64_t minv = std::numeric_limits<std::int64_t>::min();
                if ((b.intValue > 0 && a.intValue > maxv - b.intValue) ||
                    (b.intValue < 0 && a.intValue < minv - b.intValue)) {
                    ok = false;
                    err = "integer overflow in constant addition";
                    return Value::invalid();
                }
                return Value::makeInt(a.intValue + b.intValue);
            }
            if (isNum(a) && isNum(b)) {
                return Value::makeFloat(a.asFloat() + b.asFloat());
            }
            if (a.kind == Value::Kind::String && b.kind == Value::Kind::String) {
                return Value::makeString(a.stringValue + b.stringValue);
            }
            break;
        case BinaryOp::Sub:
            if (a.kind == Value::Kind::Int && b.kind == Value::Kind::Int) {
                return Value::makeInt(a.intValue - b.intValue);
            }
            if (isNum(a) && isNum(b)) {
                return Value::makeFloat(a.asFloat() - b.asFloat());
            }
            break;
        case BinaryOp::Mul:
            if (a.kind == Value::Kind::Int && b.kind == Value::Kind::Int) {
                return Value::makeInt(a.intValue * b.intValue);
            }
            if (isNum(a) && isNum(b)) {
                return Value::makeFloat(a.asFloat() * b.asFloat());
            }
            break;
        case BinaryOp::Div:
            if (a.kind == Value::Kind::Int && b.kind == Value::Kind::Int) {
                if (b.intValue == 0) {
                    ok = false;
                    err = "division by zero in constant expression";
                    return Value::invalid();
                }
                return Value::makeInt(a.intValue / b.intValue);
            }
            if (isNum(a) && isNum(b)) {
                if (b.asFloat() == 0.0) {
                    ok = false;
                    err = "division by zero in constant expression";
                    return Value::invalid();
                }
                return Value::makeFloat(a.asFloat() / b.asFloat());
            }
            break;
        case BinaryOp::Mod:
            if (a.kind == Value::Kind::Int && b.kind == Value::Kind::Int) {
                if (b.intValue == 0) {
                    ok = false;
                    err = "modulo by zero in constant expression";
                    return Value::invalid();
                }
                return Value::makeInt(a.intValue % b.intValue);
            }
            if (isNum(a) && isNum(b)) {
                double bv = b.asFloat();
                if (bv == 0.0) {
                    ok = false;
                    err = "modulo by zero in constant expression";
                    return Value::invalid();
                }
                return Value::makeFloat(std::fmod(a.asFloat(), bv));
            }
            break;
        case BinaryOp::Eq:
        case BinaryOp::NotEq: {
            bool equal = false;
            if (isNum(a) && isNum(b)) {
                equal = a.asFloat() == b.asFloat();
            } else if (a.kind == Value::Kind::Bool &&
                       b.kind == Value::Kind::Bool) {
                equal = a.boolValue == b.boolValue;
            } else if (a.kind == Value::Kind::String &&
                       b.kind == Value::Kind::String) {
                equal = a.stringValue == b.stringValue;
            } else if (a.kind == Value::Kind::Null &&
                       b.kind == Value::Kind::Null) {
                equal = true;
            } else if (a.kind == Value::Kind::Shape &&
                       b.kind == Value::Kind::Shape) {
                equal = a.shape.sameAs(b.shape);
            } else if (a.kind == b.kind && a.kind != Value::Kind::Invalid) {
                equal = a.toString() == b.toString();
            } else {
                ok = false;
                err = "incompatible operand types for equality comparison";
                return Value::invalid();
            }
            return Value::makeBool(op == BinaryOp::Eq ? equal : !equal);
        }
        case BinaryOp::Less:
        case BinaryOp::LessEq:
        case BinaryOp::Greater:
        case BinaryOp::GreaterEq: {
            double av = 0.0;
            double bv = 0.0;
            if (isNum(a) && isNum(b)) {
                av = a.asFloat();
                bv = b.asFloat();
            } else if (a.kind == Value::Kind::String &&
                       b.kind == Value::Kind::String) {
                int cmp = a.stringValue.compare(b.stringValue);
                av = static_cast<double>(cmp);
                bv = 0.0;
            } else {
                ok = false;
                err = "incompatible operand types for comparison";
                return Value::invalid();
            }
            bool r = false;
            switch (op) {
                case BinaryOp::Less: r = av < bv; break;
                case BinaryOp::LessEq: r = av <= bv; break;
                case BinaryOp::Greater: r = av > bv; break;
                case BinaryOp::GreaterEq: r = av >= bv; break;
                default: break;
            }
            return Value::makeBool(r);
        }
        case BinaryOp::And:
        case BinaryOp::Or:
            if (a.kind == Value::Kind::Bool && b.kind == Value::Kind::Bool) {
                return Value::makeBool(op == BinaryOp::And
                                           ? (a.boolValue && b.boolValue)
                                           : (a.boolValue || b.boolValue));
            }
            break;
    }
    ok = false;
    err = "invalid operand types for binary operator '" +
          std::string(binaryOpName(op)) + "'";
    return Value::invalid();
}

bool SemanticAnalyzer::tryEvalConst(const Expr& expr, Value& out,
                                    bool report) {
    auto fail = [&](const std::string& code, const std::string& msg) {
        if (report) error(code, msg, expr.span);
        out = Value::invalid();
        return false;
    };
    switch (expr.kind) {
        case Expr::Kind::Error:
            out = Value::invalid();
            return false;
        case Expr::Kind::IntLit: {
            std::int64_t v = 0;
            std::string err;
            if (!scaleIntegerLiteral(expr.intValue, expr.suffix, v, err)) {
                return fail("SEMA005", err);
            }
            out = Value::makeInt(v);
            return true;
        }
        case Expr::Kind::FloatLit: {
            double v = 0.0;
            std::string err;
            if (!scaleFloatLiteral(expr.floatValue, expr.suffix, v, err)) {
                return fail("SEMA005", err);
            }
            out = Value::makeFloat(v);
            return true;
        }
        case Expr::Kind::BoolLit:
            out = Value::makeBool(expr.boolValue);
            return true;
        case Expr::Kind::StringLit:
            out = Value::makeString(expr.stringValue);
            return true;
        case Expr::Kind::NullLit:
            out = Value::makeNull();
            return true;
        case Expr::Kind::Ident: {
            const Symbol* sym = result_.symbols.lookup(expr.name);
            if (!sym) {
                // Allow unresolved identifiers when probing silently.
                if (!report) {
                    out = Value::invalid();
                    return false;
                }
                return fail("SEMA003",
                            "unresolved identifier '" + expr.name + "'");
            }
            if (sym->hasConstValue && sym->constValue.valid()) {
                out = sym->constValue;
                return true;
            }
            return fail("SEMA004",
                        "identifier '" + expr.name +
                            "' does not have a constant value");
        }
        case Expr::Kind::Unary: {
            if (!expr.lhs) return fail("SEMA004", "malformed unary expression");
            Value v;
            if (!tryEvalConst(*expr.lhs, v, report)) {
                out = Value::invalid();
                return false;
            }
            bool ok = true;
            std::string err;
            Value r = applyUnaryConst(expr.unaryOp, v, ok, err);
            if (!ok) return fail("SEMA004", err);
            out = r;
            return true;
        }
        case Expr::Kind::Binary: {
            if (!expr.lhs || !expr.rhs) {
                return fail("SEMA004", "malformed binary expression");
            }
            Value a;
            Value b;
            if (!tryEvalConst(*expr.lhs, a, report) ||
                !tryEvalConst(*expr.rhs, b, report)) {
                out = Value::invalid();
                return false;
            }
            bool ok = true;
            std::string err;
            Value r = applyBinaryConst(expr.binaryOp, a, b, ok, err);
            if (!ok) return fail("SEMA004", err);
            out = r;
            return true;
        }
        case Expr::Kind::Conditional: {
            if (!expr.lhs || !expr.rhs || !expr.third) {
                return fail("SEMA004", "malformed conditional expression");
            }
            Value cond;
            if (!tryEvalConst(*expr.lhs, cond, report)) {
                out = Value::invalid();
                return false;
            }
            if (cond.kind != Value::Kind::Bool) {
                return fail("SEMA004",
                            "conditional expression condition must be bool");
            }
            return tryEvalConst(cond.boolValue ? *expr.rhs : *expr.third, out,
                                report);
        }
        case Expr::Kind::Shape: {
            ShapeInfo sh;
            if (!evalShapeExpr(expr, sh, false, false,
                               "constant shape expression", report)) {
                out = Value::invalid();
                return false;
            }
            out = Value::makeShape(sh);
            return true;
        }
        case Expr::Kind::List:
        case Expr::Kind::Tuple: {
            Value list;
            list.kind = Value::Kind::List;
            for (const ExprPtr& e : expr.elements) {
                if (!e) {
                    return fail("SEMA004", "malformed list element");
                }
                Value elem;
                if (!tryEvalConst(*e, elem, report)) {
                    out = Value::invalid();
                    return false;
                }
                list.list.push_back(std::move(elem));
            }
            out = std::move(list);
            return true;
        }
        case Expr::Kind::Index: {
            if (!expr.base || !expr.index) {
                return fail("SEMA004", "malformed index expression");
            }
            Value base;
            Value idx;
            if (!tryEvalConst(*expr.base, base, report) ||
                !tryEvalConst(*expr.index, idx, report)) {
                out = Value::invalid();
                return false;
            }
            if (base.kind == Value::Kind::List && idx.kind == Value::Kind::Int) {
                std::int64_t i = idx.intValue;
                if (i < 0) i += static_cast<std::int64_t>(base.list.size());
                if (i < 0 || i >= static_cast<std::int64_t>(base.list.size())) {
                    return fail("SEMA004", "index out of range in constant expression");
                }
                out = base.list[static_cast<std::size_t>(i)];
                return true;
            }
            return fail("SEMA004",
                        "only constant list indexing is supported in constant expressions");
        }
        case Expr::Kind::Member: {
            if (expr.base && expr.base->kind == Expr::Kind::Ident) {
                auto ns = namespaceSymbols_.find(expr.base->name);
                if (ns != namespaceSymbols_.end()) {
                    auto it = ns->second.find(expr.name);
                    if (it != ns->second.end() && it->second.hasConstValue) {
                        out = it->second.constValue;
                        return true;
                    }
                }
            }
            return fail("SEMA004", "member access is not a constant expression");
        }
        case Expr::Kind::Call: {
            if (!expr.base || expr.base->kind != Expr::Kind::Ident) {
                return fail("SEMA004", "call is not a constant expression");
            }
            std::string name = expr.base->name;
            std::vector<Value> args;
            for (const CallArg& a : expr.args) {
                if (!a.name.empty()) {
                    return fail("SEMA004",
                                "named arguments are not allowed in constant calls");
                }
                Value v;
                if (!a.value || !tryEvalConst(*a.value, v, report)) {
                    out = Value::invalid();
                    return false;
                }
                args.push_back(v);
            }
            auto need = [&](std::size_t n) {
                if (args.size() != n) {
                    return fail("SEMA005",
                                "function '" + name + "' expects " +
                                    std::to_string(n) + " argument(s), got " +
                                    std::to_string(args.size()));
                }
                return true;
            };
            auto num = [](const Value& v) {
                return v.kind == Value::Kind::Int ||
                       v.kind == Value::Kind::Float;
            };
            if (name == "abs" && need(1)) {
                if (!num(args[0])) return fail("SEMA004", "abs expects a number");
                if (args[0].kind == Value::Kind::Int) {
                    out = Value::makeInt(args[0].intValue < 0
                                             ? -args[0].intValue
                                             : args[0].intValue);
                } else {
                    out = Value::makeFloat(std::fabs(args[0].floatValue));
                }
                return true;
            }
            if ((name == "min" || name == "max") && args.size() >= 1) {
                for (const Value& v : args) {
                    if (!num(v)) return fail("SEMA004", name + " expects numbers");
                }
                bool useFloat = false;
                bool useMax = name == "max";
                for (const Value& v : args) {
                    if (v.kind == Value::Kind::Float) useFloat = true;
                }
                if (useFloat) {
                    double best = args[0].asFloat();
                    for (std::size_t i = 1; i < args.size(); ++i) {
                        double x = args[i].asFloat();
                        best = useMax ? std::max(best, x) : std::min(best, x);
                    }
                    out = Value::makeFloat(best);
                } else {
                    std::int64_t best = args[0].intValue;
                    for (std::size_t i = 1; i < args.size(); ++i) {
                        best = useMax ? std::max(best, args[i].intValue)
                                      : std::min(best, args[i].intValue);
                    }
                    out = Value::makeInt(best);
                }
                return true;
            }
            if ((name == "sqrt" || name == "exp" || name == "log") && need(1)) {
                if (!num(args[0])) return fail("SEMA004", name + " expects a number");
                double x = args[0].asFloat();
                if (name == "sqrt") out = Value::makeFloat(std::sqrt(x));
                else if (name == "exp") out = Value::makeFloat(std::exp(x));
                else out = Value::makeFloat(std::log(x));
                return true;
            }
            if (name == "pow" && need(2)) {
                if (!num(args[0]) || !num(args[1])) {
                    return fail("SEMA004", "pow expects numbers");
                }
                out = Value::makeFloat(std::pow(args[0].asFloat(), args[1].asFloat()));
                return true;
            }
            if (name == "clamp" && need(3)) {
                if (!num(args[0]) || !num(args[1]) || !num(args[2])) {
                    return fail("SEMA004", "clamp expects numbers");
                }
                double x = args[0].asFloat();
                double lo = args[1].asFloat();
                double hi = args[2].asFloat();
                double r = std::max(lo, std::min(hi, x));
                if (args[0].kind == Value::Kind::Int &&
                    args[1].kind == Value::Kind::Int &&
                    args[2].kind == Value::Kind::Int) {
                    out = Value::makeInt(static_cast<std::int64_t>(r));
                } else {
                    out = Value::makeFloat(r);
                }
                return true;
            }
            if ((name == "floor" || name == "ceil" || name == "round") &&
                need(1)) {
                if (!num(args[0])) return fail("SEMA004", name + " expects a number");
                double x = args[0].asFloat();
                if (name == "floor") x = std::floor(x);
                else if (name == "ceil") x = std::ceil(x);
                else x = std::round(x);
                out = Value::makeInt(static_cast<std::int64_t>(x));
                return true;
            }
            if (name == "int" && need(1)) {
                out = Value::makeInt(args[0].asInt());
                return true;
            }
            if (name == "float" && need(1)) {
                out = Value::makeFloat(args[0].asFloat());
                return true;
            }
            if (name == "bool" && need(1)) {
                out = Value::makeBool(args[0].asBool());
                return true;
            }
            if (name == "str" && need(1)) {
                out = Value::makeString(args[0].toString());
                return true;
            }
            return fail("SEMA004",
                        "call to '" + name +
                            "' is not a constant expression (or has invalid arity)");
        }
    }
    return fail("SEMA004", "expression is not constant");
}

// ---- expression type checking --------------------------------------------

bool SemanticAnalyzer::assignable(const TypeInfo& target,
                                  const TypeInfo& value) const {
    if (target.kind == TypeInfo::Kind::Error ||
        value.kind == TypeInfo::Kind::Error ||
        target.kind == TypeInfo::Kind::Unknown ||
        target.kind == TypeInfo::Kind::Any ||
        value.kind == TypeInfo::Kind::Unknown ||
        value.kind == TypeInfo::Kind::Any) {
        return true;
    }
    if (target.kind == value.kind) {
        if (target.kind == TypeInfo::Kind::Tensor) {
            if (!target.shape.known || !value.shape.known) return true;
            if (target.shape.isScalar || value.shape.isScalar) {
                return target.shape.isScalar == value.shape.isScalar;
            }
            if (target.shape.dims.size() != value.shape.dims.size())
                return false;
            for (std::size_t i = 0; i < target.shape.dims.size(); ++i) {
                const Dim& a = target.shape.dims[i];
                const Dim& b = value.shape.dims[i];
                if (a.kind == Dim::Kind::Literal &&
                    b.kind == Dim::Kind::Literal && a.value != b.value) {
                    return false;
                }
            }
            return true;
        }
        if (target.kind == TypeInfo::Kind::List ||
            target.kind == TypeInfo::Kind::Tuple) {
            if (target.elements.empty() || value.elements.empty()) return true;
            if (target.elements.size() != value.elements.size()) return false;
            for (std::size_t i = 0; i < target.elements.size(); ++i) {
                if (!assignable(target.elements[i], value.elements[i]))
                    return false;
            }
        }
        return true;
    }
    if (target.kind == TypeInfo::Kind::Float &&
        value.kind == TypeInfo::Kind::Int) {
        return true;
    }
    return false;
}

TypeInfo SemanticAnalyzer::checkIdentExpr(const Expr& expr) {
    const Symbol* sym = result_.symbols.lookup(expr.name);
    if (!sym) {
        error("SEMA003", "unresolved identifier '" + expr.name + "'",
              expr.span);
        return TypeInfo::error();
    }
    if (sym->kind == SymbolKind::Tensor) {
        auto it = result_.tensors.find(expr.name);
        if (it != result_.tensors.end()) it->second.used = true;
    }
    if (sym->kind == SymbolKind::Namespace) {
        return TypeInfo::named(TypeInfo::Kind::Namespace, sym->name);
    }
    if (sym->kind == SymbolKind::Model) {
        return TypeInfo::named(TypeInfo::Kind::Any, sym->name);
    }
    return sym->type;
}

TypeInfo SemanticAnalyzer::checkMemberExpr(const Expr& expr) {
    if (!expr.base) {
        error("SEMA020", "malformed member access expression", expr.span);
        return TypeInfo::error();
    }
    if (expr.base->kind == Expr::Kind::Ident) {
        auto ns = namespaceSymbols_.find(expr.base->name);
        if (ns != namespaceSymbols_.end()) {
            auto it = ns->second.find(expr.name);
            if (it == ns->second.end()) {
                error("SEMA020",
                      "namespace '" + expr.base->name + "' has no member '" +
                          expr.name + "'",
                      expr.span);
                return TypeInfo::error();
            }
            const Symbol* sym = result_.symbols.lookup(expr.base->name);
            if (!sym || sym->kind != SymbolKind::Namespace) {
                // namespaceSymbols_ entry without matching namespace symbol
            }
            return it->second.type;
        }
    }
    TypeInfo baseType = checkExpr(*expr.base);
    if (baseType.kind == TypeInfo::Kind::Error) return baseType;
    if (baseType.kind == TypeInfo::Kind::Tensor) {
        if (expr.name == "shape") {
            return TypeInfo::shapeType(baseType.shape);
        }
        if (expr.name == "dtype") return stringType();
        if (expr.name == "rank" || expr.name == "ndim") return intType();
        if (expr.name == "numel" || expr.name == "size") return intType();
        error("SEMA020",
              "tensor has no member '" + expr.name +
                  "' (available: shape, dtype, rank, numel)",
              expr.span);
        return TypeInfo::error();
    }
    if (baseType.kind == TypeInfo::Kind::Shape) {
        if (expr.name == "rank" || expr.name == "ndim") return intType();
        if (expr.name == "dims") return TypeInfo::list(intType());
        error("SEMA020", "shape has no member '" + expr.name + "'", expr.span);
        return TypeInfo::error();
    }
    if (baseType.kind == TypeInfo::Kind::Unknown ||
        baseType.kind == TypeInfo::Kind::Any) {
        return TypeInfo::unknown();
    }
    if (baseType.kind == TypeInfo::Kind::Namespace) {
        error("SEMA020", "unknown namespace member '" + expr.name + "'",
              expr.span);
        return TypeInfo::error();
    }
    error("SEMA020",
          "cannot access member '" + expr.name + "' on value of type " +
              baseType.toString(),
          expr.span);
    return TypeInfo::error();
}

TypeInfo SemanticAnalyzer::checkExpr(const Expr& expr) {
    switch (expr.kind) {
        case Expr::Kind::Error:
            return TypeInfo::error();
        case Expr::Kind::IntLit: {
            std::int64_t v = 0;
            std::string err;
            if (!scaleIntegerLiteral(expr.intValue, expr.suffix, v, err)) {
                error("SEMA005", err, expr.span);
            }
            return intType();
        }
        case Expr::Kind::FloatLit: {
            double v = 0.0;
            std::string err;
            if (!scaleFloatLiteral(expr.floatValue, expr.suffix, v, err)) {
                error("SEMA005", err, expr.span);
            }
            return floatType();
        }
        case Expr::Kind::BoolLit:
            return boolType();
        case Expr::Kind::StringLit:
            return stringType();
        case Expr::Kind::NullLit:
            return TypeInfo::primitive(TypeInfo::Kind::Null);
        case Expr::Kind::Ident:
            return checkIdentExpr(expr);
        case Expr::Kind::Member:
            return checkMemberExpr(expr);
        case Expr::Kind::Unary: {
            if (!expr.lhs) return TypeInfo::error();
            TypeInfo t = checkExpr(*expr.lhs);
            if (t.kind == TypeInfo::Kind::Error) return t;
            if (expr.unaryOp == UnaryOp::Not) {
                if (t.kind != TypeInfo::Kind::Bool &&
                    t.kind != TypeInfo::Kind::Unknown &&
                    t.kind != TypeInfo::Kind::Any) {
                    error("SEMA004",
                          "operator '!' requires bool operand, found " +
                              t.toString(),
                          expr.span);
                    return TypeInfo::error();
                }
                return boolType();
            }
            if (!isNumericKind(t.kind) && t.kind != TypeInfo::Kind::Unknown &&
                t.kind != TypeInfo::Kind::Any) {
                error("SEMA004",
                      "unary operator '" +
                          std::string(unaryOpName(expr.unaryOp)) +
                          "' requires a numeric operand, found " + t.toString(),
                      expr.span);
                return TypeInfo::error();
            }
            return (t.kind == TypeInfo::Kind::Unknown ||
                    t.kind == TypeInfo::Kind::Any)
                       ? TypeInfo::unknown()
                       : t;
        }
        case Expr::Kind::Binary: {
            if (!expr.lhs || !expr.rhs) return TypeInfo::error();
            TypeInfo a = checkExpr(*expr.lhs);
            TypeInfo b = checkExpr(*expr.rhs);
            if (a.kind == TypeInfo::Kind::Error ||
                b.kind == TypeInfo::Kind::Error) {
                return TypeInfo::error();
            }
            bool aAny = a.kind == TypeInfo::Kind::Unknown ||
                        a.kind == TypeInfo::Kind::Any;
            bool bAny = b.kind == TypeInfo::Kind::Unknown ||
                        b.kind == TypeInfo::Kind::Any;
            if (aAny || bAny) {
                if (expr.binaryOp == BinaryOp::And ||
                    expr.binaryOp == BinaryOp::Or) {
                    return boolType();
                }
                if (expr.binaryOp == BinaryOp::Eq ||
                    expr.binaryOp == BinaryOp::NotEq ||
                    expr.binaryOp == BinaryOp::Less ||
                    expr.binaryOp == BinaryOp::LessEq ||
                    expr.binaryOp == BinaryOp::Greater ||
                    expr.binaryOp == BinaryOp::GreaterEq) {
                    return boolType();
                }
                return TypeInfo::unknown();
            }
            switch (expr.binaryOp) {
                case BinaryOp::And:
                case BinaryOp::Or:
                    if (a.kind != TypeInfo::Kind::Bool ||
                        b.kind != TypeInfo::Kind::Bool) {
                        error("SEMA004",
                              std::string("operator '") +
                                  binaryOpName(expr.binaryOp) +
                                  "' requires bool operands, found " +
                                  a.toString() + " and " + b.toString(),
                              expr.span);
                        return TypeInfo::error();
                    }
                    return boolType();
                case BinaryOp::Eq:
                case BinaryOp::NotEq:
                    if (a.kind != b.kind && !(isNumericKind(a.kind) &&
                                              isNumericKind(b.kind))) {
                        error("SEMA004",
                              "incompatible operand types for '" +
                                  std::string(binaryOpName(expr.binaryOp)) +
                                  "': " + a.toString() + " and " +
                                  b.toString(),
                              expr.span);
                        return TypeInfo::error();
                    }
                    return boolType();
                case BinaryOp::Less:
                case BinaryOp::LessEq:
                case BinaryOp::Greater:
                case BinaryOp::GreaterEq:
                    if (!((isNumericKind(a.kind) &&
                           isNumericKind(b.kind)) ||
                          (a.kind == TypeInfo::Kind::String &&
                           b.kind == TypeInfo::Kind::String))) {
                        error("SEMA004",
                              "operator '" +
                                  std::string(binaryOpName(expr.binaryOp)) +
                                  "' requires numeric or string operands, found " +
                                  a.toString() + " and " + b.toString(),
                              expr.span);
                        return TypeInfo::error();
                    }
                    return boolType();
                case BinaryOp::Add:
                    if (a.kind == TypeInfo::Kind::String &&
                        b.kind == TypeInfo::Kind::String) {
                        return stringType();
                    }
                    if (isNumericKind(a.kind) && isNumericKind(b.kind)) {
                        return promoteNumeric(a, b);
                    }
                    error("SEMA004",
                          "operator '+' requires numeric or string operands, found " +
                              a.toString() + " and " + b.toString(),
                          expr.span);
                    return TypeInfo::error();
                case BinaryOp::Sub:
                case BinaryOp::Mul:
                case BinaryOp::Div:
                case BinaryOp::Mod:
                    if (isNumericKind(a.kind) && isNumericKind(b.kind)) {
                        return promoteNumeric(a, b);
                    }
                    error("SEMA004",
                          std::string("operator '") +
                              binaryOpName(expr.binaryOp) +
                              "' requires numeric operands, found " +
                              a.toString() + " and " + b.toString(),
                          expr.span);
                    return TypeInfo::error();
            }
            return TypeInfo::error();
        }
        case Expr::Kind::Conditional: {
            if (!expr.lhs || !expr.rhs || !expr.third) {
                return TypeInfo::error();
            }
            TypeInfo cond = checkExpr(*expr.lhs);
            if (cond.kind != TypeInfo::Kind::Bool &&
                cond.kind != TypeInfo::Kind::Unknown &&
                cond.kind != TypeInfo::Kind::Any &&
                cond.kind != TypeInfo::Kind::Error) {
                error("SEMA004",
                      "conditional condition must be bool, found " +
                          cond.toString(),
                      expr.lhs->span);
            }
            TypeInfo a = checkExpr(*expr.rhs);
            TypeInfo b = checkExpr(*expr.third);
            if (a.kind == TypeInfo::Kind::Error ||
                b.kind == TypeInfo::Kind::Error) {
                return TypeInfo::error();
            }
            bool aAny = a.kind == TypeInfo::Kind::Unknown ||
                        a.kind == TypeInfo::Kind::Any;
            bool bAny = b.kind == TypeInfo::Kind::Unknown ||
                        b.kind == TypeInfo::Kind::Any;
            if (aAny) return b;
            if (bAny) return a;
            if (a.kind == b.kind && isNumericKind(a.kind)) {
                return promoteNumeric(a, b);
            }
            if (a.kind == b.kind) {
                if (a.kind == TypeInfo::Kind::Tensor &&
                    !assignable(a, b) && !assignable(b, a)) {
                    error("SEMA004",
                          "conditional branches have incompatible tensor shapes " +
                              a.toString() + " and " + b.toString(),
                          expr.span);
                    return TypeInfo::error();
                }
                return a;
            }
            if (isNumericKind(a.kind) && isNumericKind(b.kind)) {
                return promoteNumeric(a, b);
            }
            error("SEMA004",
                  "conditional branches have incompatible types " +
                      a.toString() + " and " + b.toString(),
                  expr.span);
            return TypeInfo::error();
        }
        case Expr::Kind::Call:
            return checkCallExpr(expr);
        case Expr::Kind::Index: {
            if (!expr.base || !expr.index) return TypeInfo::error();
            TypeInfo baseType = checkExpr(*expr.base);
            TypeInfo idxType = checkExpr(*expr.index);
            if (baseType.kind == TypeInfo::Kind::Error ||
                idxType.kind == TypeInfo::Kind::Error) {
                return TypeInfo::error();
            }
            if (idxType.kind != TypeInfo::Kind::Int &&
                idxType.kind != TypeInfo::Kind::Unknown &&
                idxType.kind != TypeInfo::Kind::Any) {
                error("SEMA004",
                      "index expression must be int, found " +
                          idxType.toString(),
                      expr.index->span);
                return TypeInfo::error();
            }
            if (baseType.kind == TypeInfo::Kind::List) {
                return baseType.elements.empty() ? TypeInfo::unknown()
                                                 : baseType.elements[0];
            }
            if (baseType.kind == TypeInfo::Kind::Tuple) {
                bool ok = false;
                Value iv = tryEvalConst(*expr.index, ok, false);
                if (ok && iv.kind == Value::Kind::Int) {
                    std::int64_t i = iv.intValue;
                    if (i < 0) i += static_cast<std::int64_t>(baseType.elements.size());
                    if (i >= 0 &&
                        i < static_cast<std::int64_t>(baseType.elements.size())) {
                        return baseType.elements[static_cast<std::size_t>(i)];
                    }
                    error("SEMA004", "tuple index out of range", expr.index->span);
                    return TypeInfo::error();
                }
                return TypeInfo::unknown();
            }
            if (baseType.kind == TypeInfo::Kind::Tensor) {
                return TypeInfo::tensor(ShapeInfo::unknown(), baseType.name);
            }
            if (baseType.kind == TypeInfo::Kind::Shape) {
                return intType();
            }
            if (baseType.kind == TypeInfo::Kind::String) {
                return stringType();
            }
            if (baseType.kind == TypeInfo::Kind::Unknown ||
                baseType.kind == TypeInfo::Kind::Any) {
                return TypeInfo::unknown();
            }
            error("SEMA004",
                  "cannot index value of type " + baseType.toString(),
                  expr.span);
            return TypeInfo::error();
        }
        case Expr::Kind::Tuple: {
            std::vector<TypeInfo> elems;
            elems.reserve(expr.elements.size());
            for (const ExprPtr& e : expr.elements) {
                if (!e) {
                    elems.push_back(TypeInfo::error());
                } else {
                    elems.push_back(checkExpr(*e));
                }
            }
            return TypeInfo::tuple(std::move(elems));
        }
        case Expr::Kind::List: {
            TypeInfo unified = TypeInfo::unknown();
            bool first = true;
            for (const ExprPtr& e : expr.elements) {
                if (!e) continue;
                TypeInfo t = checkExpr(*e);
                if (t.kind == TypeInfo::Kind::Error) continue;
                if (first) {
                    unified = t;
                    first = false;
                    continue;
                }
                if (unified.kind == t.kind && isNumericKind(t.kind)) {
                    unified = promoteNumeric(unified, t);
                } else if (unified.kind != t.kind &&
                           !(isNumericKind(unified.kind) &&
                             isNumericKind(t.kind)) &&
                           unified.kind != TypeInfo::Kind::Unknown &&
                           unified.kind != TypeInfo::Kind::Any &&
                           t.kind != TypeInfo::Kind::Unknown &&
                           t.kind != TypeInfo::Kind::Any) {
                    error("SEMA004",
                          "list elements have incompatible types " +
                              unified.toString() + " and " + t.toString(),
                          e->span);
                }
            }
            return TypeInfo::list(unified);
        }
        case Expr::Kind::Shape: {
            ShapeInfo sh;
            evalShapeExpr(expr, sh, true, false, "shape expression", true);
            return TypeInfo::shapeType(sh);
        }
    }
    return TypeInfo::unknown();
}

bool SemanticAnalyzer::expectBoolExpr(const Expr& expr,
                                      const std::string& context) {
    TypeInfo t = checkExpr(expr);
    if (t.kind == TypeInfo::Kind::Bool ||
        t.kind == TypeInfo::Kind::Unknown ||
        t.kind == TypeInfo::Kind::Any ||
        t.kind == TypeInfo::Kind::Error) {
        return true;
    }
    error("SEMA004",
          context + " must be bool, found " + t.toString(), expr.span);
    return false;
}

// ---- call checking --------------------------------------------------------

TypeInfo SemanticAnalyzer::checkCallExpr(const Expr& expr) {
    if (!expr.base) return TypeInfo::error();
    if (expr.base->kind == Expr::Kind::Ident) {
        const std::string& name = expr.base->name;
        auto opIt = ops_.find(name);
        if (opIt != ops_.end()) {
            return checkOpCall(name, opIt->second, expr);
        }
        if (builtinFunctionRegistry().find(name) !=
            builtinFunctionRegistry().end()) {
            return checkBuiltinFunctionCall(name, expr);
        }
        for (const CallArg& a : expr.args) {
            if (a.value) checkExpr(*a.value);
        }
        error("SEMA011",
              "unknown op or function '" + name + "'", expr.span);
        return TypeInfo::error();
    }
    if (expr.base->kind == Expr::Kind::Member && expr.base->base &&
        expr.base->base->kind == Expr::Kind::Ident) {
        const std::string& alias = expr.base->base->name;
        const std::string& opName = expr.base->name;
        auto ns = namespaceOps_.find(alias);
        if (ns != namespaceOps_.end()) {
            auto it = ns->second.find(opName);
            if (it != ns->second.end()) {
                return checkOpCall(alias + "." + opName, it->second, expr);
            }
        }
        error("SEMA011",
              "unknown op '" + alias + "." + opName + "'", expr.span);
        return TypeInfo::error();
    }
    error("SEMA011", "expression is not callable", expr.span);
    return TypeInfo::error();
}

TypeInfo SemanticAnalyzer::checkBuiltinFunctionCall(
    const std::string& name, const Expr& expr) {
    std::vector<TypeInfo> args;
    std::vector<Span> argSpans;
    for (const CallArg& a : expr.args) {
        if (!a.name.empty()) {
            error("SEMA007",
                  "builtin function '" + name +
                      "' does not accept named argument '" + a.name + "'",
                  a.span);
        }
        args.push_back(a.value ? checkExpr(*a.value) : TypeInfo::error());
        argSpans.push_back(a.value ? a.value->span : a.span);
    }
    auto arity = [&](std::size_t minN, std::size_t maxN) {
        if (args.size() < minN || args.size() > maxN) {
            std::string expect = minN == maxN
                                     ? std::to_string(minN)
                                     : std::to_string(minN) + " to " +
                                           std::to_string(maxN);
            error("SEMA012",
                  "function '" + name + "' expects " + expect +
                      " argument(s), got " + std::to_string(args.size()),
                  expr.span);
            return false;
        }
        return true;
    };
    auto requireNumeric = [&](std::size_t idx) {
        const TypeInfo& t = args[idx];
        if (isNumericKind(t.kind) || t.kind == TypeInfo::Kind::Unknown ||
            t.kind == TypeInfo::Kind::Any || t.kind == TypeInfo::Kind::Error) {
            return true;
        }
        error("SEMA004",
              "argument " + std::to_string(idx + 1) + " to '" + name +
                  "' must be numeric, found " + t.toString(),
              argSpans[idx]);
        return false;
    };
    auto requireInt = [&](std::size_t idx) {
        const TypeInfo& t = args[idx];
        if (t.kind == TypeInfo::Kind::Int ||
            t.kind == TypeInfo::Kind::Unknown ||
            t.kind == TypeInfo::Kind::Any || t.kind == TypeInfo::Kind::Error) {
            return true;
        }
        error("SEMA004",
              "argument " + std::to_string(idx + 1) + " to '" + name +
                  "' must be int, found " + t.toString(),
              argSpans[idx]);
        return false;
    };
    if (name == "len") {
        if (!arity(1, 1)) return TypeInfo::unknown();
        return intType();
    }
    if (name == "range") {
        if (!arity(1, 3)) return TypeInfo::unknown();
        for (std::size_t i = 0; i < args.size(); ++i) requireInt(i);
        return TypeInfo::list(intType());
    }
    if (name == "min" || name == "max") {
        if (args.empty()) {
            arity(1, 1);
            return TypeInfo::unknown();
        }
        TypeInfo result = intType();
        for (std::size_t i = 0; i < args.size(); ++i) {
            requireNumeric(i);
            if (args[i].kind == TypeInfo::Kind::Float) result = floatType();
        }
        return result;
    }
    if (name == "abs") {
        if (!arity(1, 1)) return TypeInfo::unknown();
        requireNumeric(0);
        if (args[0].kind == TypeInfo::Kind::Float) return floatType();
        if (args[0].kind == TypeInfo::Kind::Int) return intType();
        return TypeInfo::unknown();
    }
    if (name == "sqrt" || name == "exp" || name == "log") {
        if (!arity(1, 1)) return TypeInfo::unknown();
        requireNumeric(0);
        return floatType();
    }
    if (name == "pow") {
        if (!arity(2, 2)) return TypeInfo::unknown();
        requireNumeric(0);
        requireNumeric(1);
        return floatType();
    }
    if (name == "clamp") {
        if (!arity(3, 3)) return TypeInfo::unknown();
        TypeInfo result = intType();
        for (std::size_t i = 0; i < 3; ++i) {
            requireNumeric(i);
            if (args[i].kind == TypeInfo::Kind::Float) result = floatType();
        }
        return result;
    }
    if (name == "int") {
        if (!arity(1, 1)) return TypeInfo::unknown();
        return intType();
    }
    if (name == "float") {
        if (!arity(1, 1)) return TypeInfo::unknown();
        return floatType();
    }
    if (name == "bool") {
        if (!arity(1, 1)) return TypeInfo::unknown();
        return boolType();
    }
    if (name == "str") {
        if (!arity(1, 1)) return TypeInfo::unknown();
        return stringType();
    }
    if (name == "floor" || name == "ceil" || name == "round") {
        if (!arity(1, 1)) return TypeInfo::unknown();
        requireNumeric(0);
        return intType();
    }
    if (name == "shape") {
        if (!arity(1, 1)) return TypeInfo::unknown();
        if (args[0].kind == TypeInfo::Kind::Tensor ||
            args[0].kind == TypeInfo::Kind::Shape) {
            return TypeInfo::shapeType(args[0].shape);
        }
        if (args[0].kind == TypeInfo::Kind::Unknown ||
            args[0].kind == TypeInfo::Kind::Any ||
            args[0].kind == TypeInfo::Kind::Error) {
            return TypeInfo::shapeType();
        }
        error("SEMA004", "shape() expects a tensor or shape argument",
              argSpans[0]);
        return TypeInfo::shapeType();
    }
    if (name == "size") {
        if (!arity(1, 1)) return TypeInfo::unknown();
        return intType();
    }
    error("SEMA011", "unknown builtin function '" + name + "'", expr.span);
    return TypeInfo::error();
}

bool SemanticAnalyzer::checkAttrValue(const Expr& expr,
                                      const OpAttributeInfo& spec,
                                      Value& out, const std::string& context) {
    TypeInfo::Kind kind = spec.type.kind;
    if (kind == TypeInfo::Kind::Unknown || kind == TypeInfo::Kind::Any) {
        if (expr.kind == Expr::Kind::Ident) {
            out = Value::makeIdentifier(expr.name);
            return true;
        }
        bool ok = false;
        Value v = tryEvalConst(expr, ok, false);
        if (!ok) {
            checkExpr(expr);
            return false;
        }
        out = v;
        return true;
    }
    if (kind == TypeInfo::Kind::String) {
        std::string s;
        if (expr.kind == Expr::Kind::Ident) {
            s = expr.name;
        } else if (expr.kind == Expr::Kind::StringLit) {
            s = expr.stringValue;
        } else {
            error("SEMA009", context + " expects a string or identifier",
                  expr.span);
            return false;
        }
        if (!valueInAllowed(s, spec.allowed, context, result_.diagnostics,
                            expr.span)) {
            return false;
        }
        out = Value::makeString(s);
        return true;
    }
    if (kind == TypeInfo::Kind::Bool) {
        bool ok = false;
        Value v = tryEvalConst(expr, ok, true);
        if (!ok) return false;
        if (v.kind != Value::Kind::Bool) {
            error("SEMA009", context + " expects a bool value", expr.span);
            return false;
        }
        out = v;
        return true;
    }
    if (kind == TypeInfo::Kind::Int) {
        bool ok = false;
        Value v = tryEvalConst(expr, ok, true);
        if (!ok) return false;
        if (v.kind != Value::Kind::Int) {
            error("SEMA009", context + " expects an integer value", expr.span);
            return false;
        }
        if (spec.hasMin && static_cast<double>(v.intValue) < spec.minValue) {
            error("SEMA009",
                  context + " must be >= " + Value::makeFloat(spec.minValue).toString(),
                  expr.span);
            return false;
        }
        if (spec.hasMax && static_cast<double>(v.intValue) > spec.maxValue) {
            error("SEMA009",
                  context + " must be <= " + Value::makeFloat(spec.maxValue).toString(),
                  expr.span);
            return false;
        }
        out = v;
        return true;
    }
    if (kind == TypeInfo::Kind::Float) {
        bool ok = false;
        Value v = tryEvalConst(expr, ok, true);
        if (!ok) return false;
        if (v.kind == Value::Kind::Int) {
            v = Value::makeFloat(static_cast<double>(v.intValue));
        }
        if (v.kind != Value::Kind::Float) {
            error("SEMA009", context + " expects a numeric value", expr.span);
            return false;
        }
        if (spec.hasMin && v.floatValue < spec.minValue) {
            error("SEMA009",
                  context + " must be >= " + Value::makeFloat(spec.minValue).toString(),
                  expr.span);
            return false;
        }
        if (spec.hasMax && v.floatValue > spec.maxValue) {
            error("SEMA009",
                  context + " must be <= " + Value::makeFloat(spec.maxValue).toString(),
                  expr.span);
            return false;
        }
        out = v;
        return true;
    }
    if (kind == TypeInfo::Kind::Shape) {
        ShapeInfo sh;
        if (!shapeFromAttrExpr(expr, sh, true, context)) return false;
        out = Value::makeShape(sh);
        return true;
    }
    if (kind == TypeInfo::Kind::List) {
        if (expr.kind != Expr::Kind::List && expr.kind != Expr::Kind::Tuple) {
            error("SEMA009", context + " expects a list", expr.span);
            return false;
        }
        Value list;
        list.kind = Value::Kind::List;
        for (const ExprPtr& e : expr.elements) {
            Value elem;
            if (!e || !tryEvalConst(*e, elem, true)) return false;
            list.list.push_back(std::move(elem));
        }
        out = std::move(list);
        return true;
    }
    // Tensor and other expected types: type check and store raw description.
    TypeInfo t = checkExpr(expr);
    if (t.kind == TypeInfo::Kind::Error) return false;
    bool ok = false;
    Value v = tryEvalConst(expr, ok, false);
    if (ok) {
        out = v;
    } else {
        out = Value::makeRaw(describeExpr(expr));
    }
    return true;
}

TypeInfo SemanticAnalyzer::checkOpCall(const std::string& displayName,
                                       const OpSignature& sig,
                                       const Expr& callExpr) {
    const std::vector<OpParamInfo>& params = sig.params;
    const std::size_t nparams = params.size();
    std::vector<TypeInfo> paramTypes(nparams, TypeInfo::unknown());
    std::vector<bool> bound(nparams, false);
    std::vector<TypeInfo> extraTypes;
    std::map<std::string, Value> attrs;
    std::set<std::string> providedAttrs;
    std::size_t nextSlot = 0;
    std::size_t suppliedArgs = 0;

    auto paramIndex = [&](const std::string& name) -> int {
        for (std::size_t i = 0; i < nparams; ++i) {
            if (params[i].name == name) return static_cast<int>(i);
        }
        return -1;
    };
    auto attrSpecFor = [&](const std::string& name) -> const OpAttributeInfo* {
        for (const OpAttributeInfo& a : sig.attributes) {
            if (a.name == name) return &a;
        }
        return nullptr;
    };
    auto checkParamType = [&](std::size_t idx, const TypeInfo& actual,
                              const Span& span) {
        const TypeInfo& expected = params[idx].type;
        if (expected.kind == TypeInfo::Kind::Tensor) {
            if (actual.kind != TypeInfo::Kind::Tensor &&
                actual.kind != TypeInfo::Kind::Unknown &&
                actual.kind != TypeInfo::Kind::Any &&
                actual.kind != TypeInfo::Kind::Error) {
                error("SEMA004",
                      "argument '" + params[idx].name + "' to op '" +
                          displayName + "' must be a tensor, found " +
                          actual.toString(),
                      span);
            }
            return;
        }
        if (expected.kind == TypeInfo::Kind::Unknown ||
            expected.kind == TypeInfo::Kind::Any ||
            actual.kind == TypeInfo::Kind::Error ||
            actual.kind == TypeInfo::Kind::Unknown ||
            actual.kind == TypeInfo::Kind::Any) {
            return;
        }
        if (!assignable(expected, actual)) {
            error("SEMA004",
                  "argument '" + params[idx].name + "' to op '" + displayName +
                      "' expects " + expected.toString() + ", found " +
                      actual.toString(),
                  span);
        }
    };

    for (const CallArg& arg : callExpr.args) {
        if (!arg.value) continue;
        if (arg.name.empty()) {
            ++suppliedArgs;
            while (nextSlot < nparams && bound[nextSlot]) ++nextSlot;
            if (nextSlot < nparams) {
                std::size_t idx = nextSlot++;
                bound[idx] = true;
                TypeInfo t = checkExpr(*arg.value);
                paramTypes[idx] = t;
                checkParamType(idx, t, arg.value->span);
            } else {
                TypeInfo t = checkExpr(*arg.value);
                if (sig.variadic) {
                    extraTypes.push_back(t);
                    if (t.kind != TypeInfo::Kind::Tensor &&
                        t.kind != TypeInfo::Kind::Unknown &&
                        t.kind != TypeInfo::Kind::Any &&
                        t.kind != TypeInfo::Kind::Error) {
                        error("SEMA004",
                              "variadic argument to op '" + displayName +
                                  "' must be a tensor, found " + t.toString(),
                              arg.value->span);
                    }
                }
            }
            continue;
        }
        int pidx = paramIndex(arg.name);
        const OpAttributeInfo* spec = attrSpecFor(arg.name);
        if (pidx >= 0 && spec == nullptr) {
            ++suppliedArgs;
            if (bound[static_cast<std::size_t>(pidx)]) {
                error("SEMA006",
                      "argument '" + arg.name + "' to op '" + displayName +
                          "' is specified more than once",
                      arg.span);
            } else {
                bound[static_cast<std::size_t>(pidx)] = true;
                TypeInfo t = checkExpr(*arg.value);
                paramTypes[static_cast<std::size_t>(pidx)] = t;
                checkParamType(static_cast<std::size_t>(pidx), t,
                               arg.value->span);
            }
            continue;
        }
        if (spec == nullptr) {
            error("SEMA007",
                  "unknown attribute '" + arg.name + "' for op '" +
                      displayName + "'",
                  arg.span);
            continue;
        }
        if (providedAttrs.count(arg.name)) {
            error("SEMA006",
                  "attribute '" + arg.name + "' is specified more than once for op '" +
                      displayName + "'",
                  arg.span);
            continue;
        }
        providedAttrs.insert(arg.name);
        Value v;
        if (checkAttrValue(*arg.value, *spec, v,
                           "attribute '" + arg.name + "' of op '" +
                               displayName + "'")) {
            attrs[arg.name] = v;
        }
    }

    if (sig.maxArgs >= 0 &&
        suppliedArgs > static_cast<std::size_t>(sig.maxArgs)) {
        error("SEMA012",
              "op '" + displayName + "' expects at most " +
                  std::to_string(sig.maxArgs) + " argument(s), got " +
                  std::to_string(suppliedArgs),
              callExpr.span);
    }
    bool reportedMissingParam = false;
    for (std::size_t i = 0; i < nparams; ++i) {
        if (!params[i].optional && !bound[i]) {
            error("SEMA012",
                  "missing required argument '" + params[i].name +
                      "' for op '" + displayName + "'",
                  callExpr.span);
            reportedMissingParam = true;
        }
    }
    if (!reportedMissingParam &&
        suppliedArgs < static_cast<std::size_t>(sig.minArgs)) {
        error("SEMA012",
              "op '" + displayName + "' expects at least " +
                  std::to_string(sig.minArgs) + " argument(s), got " +
                  std::to_string(suppliedArgs),
              callExpr.span);
    }
    for (const OpAttributeInfo& spec : sig.attributes) {
        if (spec.required && !providedAttrs.count(spec.name)) {
            error("SEMA008",
                  "missing required attribute '" + spec.name + "' for op '" +
                      displayName + "'",
                  callExpr.span);
        } else if (!providedAttrs.count(spec.name) && spec.hasDefault) {
            attrs[spec.name] = spec.defaultValue;
        }
    }

    return inferOpShape(displayName, sig, paramTypes, extraTypes, attrs,
                        callExpr.span);
}

TypeInfo SemanticAnalyzer::inferOpShape(
    const std::string& displayName, const OpSignature& sig,
    const std::vector<TypeInfo>& paramTypes,
    const std::vector<TypeInfo>& extraTypes,
    const std::map<std::string, Value>& attrs, const Span& span) {
    for (const TypeInfo& t : paramTypes) {
        if (t.kind == TypeInfo::Kind::Error) return TypeInfo::error();
    }
    auto shapeOf = [&](std::size_t idx) -> ShapeInfo {
        if (idx < paramTypes.size() &&
            paramTypes[idx].kind == TypeInfo::Kind::Tensor) {
            return paramTypes[idx].shape;
        }
        return ShapeInfo::unknown();
    };
    auto dtypeOf = [&](std::size_t idx) -> std::string {
        if (idx < paramTypes.size() &&
            paramTypes[idx].kind == TypeInfo::Kind::Tensor) {
            return paramTypes[idx].name;
        }
        return std::string();
    };
    auto attrValue = [&](const std::string& name) -> const Value* {
        auto it = attrs.find(name);
        if (it == attrs.end()) return nullptr;
        return &it->second;
    };
    auto attrInt = [&](const std::string& name, std::int64_t fallback) {
        const Value* v = attrValue(name);
        return (v && v->kind == Value::Kind::Int) ? v->intValue : fallback;
    };
    auto attrBool = [&](const std::string& name, bool fallback) {
        const Value* v = attrValue(name);
        return (v && v->kind == Value::Kind::Bool) ? v->boolValue : fallback;
    };
    auto normalizeAxis = [&](std::int64_t axis, std::size_t rank,
                             bool& ok) -> std::size_t {
        ok = true;
        if (axis < 0) axis += static_cast<std::int64_t>(rank);
        if (axis < 0 || axis >= static_cast<std::int64_t>(rank)) {
            ok = false;
            return 0;
        }
        return static_cast<std::size_t>(axis);
    };

    switch (sig.shapeRule) {
        case ShapeRule::SameAsFirst: {
            if (paramTypes.empty()) return TypeInfo::tensor();
            return TypeInfo::tensor(shapeOf(0), dtypeOf(0));
        }
        case ShapeRule::Scalar: {
            return TypeInfo::tensor(ShapeInfo::scalar(), dtypeOf(0));
        }
        case ShapeRule::Broadcast: {
            if (paramTypes.size() < 2) return TypeInfo::tensor();
            ShapeInfo a = shapeOf(0);
            ShapeInfo b = shapeOf(1);
            ShapeInfo out;
            if (!broadcastShapes(a, b, out)) {
                error("SEMA010",
                      "shape mismatch in op '" + displayName +
                          "': cannot broadcast " + a.toString() + " with " +
                          b.toString(),
                      span);
                return TypeInfo::tensor();
            }
            return TypeInfo::tensor(out, dtypeOf(0));
        }
        case ShapeRule::MatMul: {
            if (paramTypes.size() < 2) return TypeInfo::tensor();
            ShapeInfo a = shapeOf(0);
            ShapeInfo b = shapeOf(1);
            std::string dt = dtypeOf(0);
            if (!a.known || !b.known) return TypeInfo::tensor(ShapeInfo::unknown(), dt);
            if (a.isScalar || b.isScalar) {
                error("SEMA010",
                      "matmul requires tensor operands of rank >= 2, found " +
                          a.toString() + " and " + b.toString(),
                      span);
                return TypeInfo::tensor(ShapeInfo::unknown(), dt);
            }
            std::vector<Dim> ad = a.dims;
            std::vector<Dim> bd = b.dims;
            if (attrBool("transpose_a", false) && ad.size() >= 2) {
                std::swap(ad[ad.size() - 2], ad[ad.size() - 1]);
            }
            if (attrBool("transpose_b", false) && bd.size() >= 2) {
                std::swap(bd[bd.size() - 2], bd[bd.size() - 1]);
            }
            if (ad.size() < 2 || bd.size() < 2) {
                error("SEMA010",
                      "matmul requires tensor operands of rank >= 2, found " +
                          a.toString() + " and " + b.toString(),
                      span);
                return TypeInfo::tensor(ShapeInfo::unknown(), dt);
            }
            const Dim& innerA = ad[ad.size() - 1];
            const Dim& innerB = bd[bd.size() - 2];
            if (innerA.kind == Dim::Kind::Literal &&
                innerB.kind == Dim::Kind::Literal &&
                innerA.value != innerB.value) {
                error("SEMA010",
                      "matmul inner dimension mismatch in op '" + displayName +
                          "': " + innerA.toString() + " vs " +
                          innerB.toString(),
                      span);
            }
            ShapeInfo ap;
            ap.known = true;
            ap.isScalar = ad.size() == 2;
            ap.dims.assign(ad.begin(), ad.end() - 2);
            ShapeInfo bp;
            bp.known = true;
            bp.isScalar = bd.size() == 2;
            bp.dims.assign(bd.begin(), bd.end() - 2);
            ShapeInfo prefix;
            if (!broadcastShapes(ap, bp, prefix)) {
                error("SEMA010",
                      "matmul batch dimensions are incompatible in op '" +
                          displayName + "'",
                      span);
                return TypeInfo::tensor(ShapeInfo::unknown(), dt);
            }
            ShapeInfo out;
            out.known = true;
            out.isScalar = false;
            out.dims = prefix.dims;
            out.dims.push_back(ad[ad.size() - 2]);
            out.dims.push_back(bd[bd.size() - 1]);
            return TypeInfo::tensor(out, dt);
        }
        case ShapeRule::Linear: {
            if (paramTypes.size() < 2) return TypeInfo::tensor();
            ShapeInfo x = shapeOf(0);
            ShapeInfo w = shapeOf(1);
            std::string dt = dtypeOf(0);
            if (!w.known) return TypeInfo::tensor(ShapeInfo::unknown(), dt);
            if (w.isScalar || w.dims.size() != 2) {
                error("SEMA010",
                      "linear weight must have shape [out_features, in_features], found " +
                          w.toString(),
                      span);
                return TypeInfo::tensor(ShapeInfo::unknown(), dt);
            }
            if (paramTypes.size() >= 3 &&
                paramTypes[2].kind == TypeInfo::Kind::Tensor &&
                paramTypes[2].shape.known) {
                const ShapeInfo& bs = paramTypes[2].shape;
                if (bs.isScalar || bs.dims.size() != 1) {
                    error("SEMA010",
                          "linear bias must have rank 1, found " +
                              bs.toString(),
                          span);
                } else if (bs.dims[0].kind == Dim::Kind::Literal &&
                           w.dims[0].kind == Dim::Kind::Literal &&
                           bs.dims[0].value != w.dims[0].value) {
                    error("SEMA010",
                          "linear bias length " + bs.dims[0].toString() +
                              " does not match output features " +
                              w.dims[0].toString(),
                          span);
                }
            }
            if (!x.known) return TypeInfo::tensor(ShapeInfo::unknown(), dt);
            if (x.isScalar || x.dims.empty()) {
                error("SEMA010",
                      "linear input must have rank >= 1, found " +
                          x.toString(),
                      span);
                return TypeInfo::tensor(ShapeInfo::unknown(), dt);
            }
            const Dim& inDim = x.dims.back();
            if (inDim.kind == Dim::Kind::Literal &&
                w.dims[1].kind == Dim::Kind::Literal &&
                inDim.value != w.dims[1].value) {
                error("SEMA010",
                      "linear input feature mismatch in op '" + displayName +
                          "': input has " + inDim.toString() +
                          ", weight expects " + w.dims[1].toString(),
                      span);
            }
            ShapeInfo out = x;
            out.dims.back() = w.dims[0];
            return TypeInfo::tensor(out, dt);
        }
        case ShapeRule::Embedding: {
            if (paramTypes.size() < 2) return TypeInfo::tensor();
            ShapeInfo ids = shapeOf(0);
            ShapeInfo w = shapeOf(1);
            std::string dt = dtypeOf(1);
            if (w.known) {
                if (w.isScalar || w.dims.size() != 2) {
                    error("SEMA010",
                          "embedding weight must have shape [vocab, dim], found " +
                              w.toString(),
                          span);
                    return TypeInfo::tensor(ShapeInfo::unknown(), dt);
                }
                if (ids.known) {
                    ShapeInfo out;
                    out.known = true;
                    out.isScalar = false;
                    if (!ids.isScalar) out.dims = ids.dims;
                    out.dims.push_back(w.dims[1]);
                    return TypeInfo::tensor(out, dt);
                }
            }
            return TypeInfo::tensor(ShapeInfo::unknown(), dt);
        }
        case ShapeRule::Attention: {
            if (paramTypes.empty()) return TypeInfo::tensor();
            return TypeInfo::tensor(shapeOf(0), dtypeOf(0));
        }
        case ShapeRule::ReshapeAttr: {
            const Value* sv = attrValue("shape");
            if (!sv || sv->kind != Value::Kind::Shape) {
                return TypeInfo::tensor(ShapeInfo::unknown(), dtypeOf(0));
            }
            ShapeInfo target = sv->shape;
            ShapeInfo in = shapeOf(0);
            if (in.known && target.known) {
                bool inAllLit = !in.isScalar;
                std::int64_t inNumel = 1;
                if (in.isScalar) inNumel = 1;
                for (const Dim& d : in.dims) {
                    if (d.kind == Dim::Kind::Literal) {
                        inNumel *= d.value;
                    } else {
                        inAllLit = false;
                        break;
                    }
                }
                if (in.isScalar) inAllLit = true;
                int wildcardIdx = -1;
                int wildcardCount = 0;
                std::int64_t targetNumel = 1;
                bool targetAllLit = true;
                for (std::size_t i = 0; i < target.dims.size(); ++i) {
                    const Dim& d = target.dims[i];
                    if (d.kind != Dim::Kind::Literal) {
                        targetAllLit = false;
                        break;
                    }
                    if (d.value == -1) {
                        wildcardIdx = static_cast<int>(i);
                        ++wildcardCount;
                    } else {
                        targetNumel *= d.value;
                    }
                }
                if (target.isScalar && !target.dims.empty()) targetAllLit = false;
                if (inAllLit && targetAllLit) {
                    if (wildcardCount > 1) {
                        error("SEMA010",
                              "reshape shape may contain at most one -1 dimension",
                              span);
                    } else if (wildcardIdx >= 0) {
                        if (targetNumel <= 0 || inNumel % targetNumel != 0) {
                            error("SEMA010",
                                  "cannot reshape " + in.toString() +
                                      " to " + target.toString() +
                                      ": element counts are incompatible",
                                  span);
                        } else {
                            target.dims[static_cast<std::size_t>(wildcardIdx)] =
                                Dim::literal(inNumel / targetNumel);
                        }
                    } else if (inNumel != targetNumel) {
                        error("SEMA010",
                              "cannot reshape " + in.toString() + " to " +
                                  target.toString() +
                                  ": element counts differ (" +
                                  std::to_string(inNumel) + " vs " +
                                  std::to_string(targetNumel) + ")",
                              span);
                    }
                }
            }
            return TypeInfo::tensor(target, dtypeOf(0));
        }
        case ShapeRule::Concat: {
            std::vector<ShapeInfo> shapes;
            for (std::size_t i = 0; i < paramTypes.size(); ++i) {
                shapes.push_back(shapeOf(i));
            }
            for (const TypeInfo& t : extraTypes) {
                shapes.push_back(t.kind == TypeInfo::Kind::Tensor
                                     ? t.shape
                                     : ShapeInfo::unknown());
            }
            if (shapes.size() < 2) return TypeInfo::tensor();
            bool allKnown = true;
            std::size_t rank = 0;
            for (const ShapeInfo& s : shapes) {
                if (!s.known || s.isScalar) {
                    allKnown = false;
                    break;
                }
                if (rank == 0) rank = s.dims.size();
                if (s.dims.size() != rank) {
                    error("SEMA010",
                          "concat requires all inputs to have the same rank; found " +
                              std::to_string(rank) + " and " +
                              std::to_string(s.dims.size()),
                          span);
                    return TypeInfo::tensor(ShapeInfo::unknown(), dtypeOf(0));
                }
            }
            std::int64_t axis = attrInt("axis", 0);
            if (!allKnown) {
                return TypeInfo::tensor(ShapeInfo::unknown(), dtypeOf(0));
            }
            bool ok = true;
            std::size_t ax = normalizeAxis(axis, rank, ok);
            if (!ok) {
                error("SEMA010",
                      "concat axis " + std::to_string(axis) +
                          " is out of range for rank " + std::to_string(rank),
                      span);
                return TypeInfo::tensor(ShapeInfo::unknown(), dtypeOf(0));
            }
            ShapeInfo out;
            out.known = true;
            out.isScalar = false;
            out.dims = shapes[0].dims;
            for (std::size_t i = 0; i < rank; ++i) {
                if (i == ax) continue;
                const Dim& ref = shapes[0].dims[i];
                for (std::size_t s = 1; s < shapes.size(); ++s) {
                    const Dim& cur = shapes[s].dims[i];
                    if (ref.kind == Dim::Kind::Literal &&
                        cur.kind == Dim::Kind::Literal &&
                        ref.value != cur.value) {
                        error("SEMA010",
                              "concat non-axis dimension mismatch at dim " +
                                  std::to_string(i) + ": " +
                                  ref.toString() + " vs " + cur.toString(),
                              span);
                    }
                }
            }
            std::int64_t sum = 0;
            bool sumKnown = true;
            for (const ShapeInfo& s : shapes) {
                if (s.dims[ax].kind == Dim::Kind::Literal) {
                    sum += s.dims[ax].value;
                } else {
                    sumKnown = false;
                    break;
                }
            }
            out.dims[ax] = sumKnown ? Dim::literal(sum) : Dim::unknown();
            return TypeInfo::tensor(out, dtypeOf(0));
        }
        case ShapeRule::Transpose: {
            ShapeInfo x = shapeOf(0);
            if (!x.known || x.isScalar) {
                return TypeInfo::tensor(ShapeInfo::unknown(), dtypeOf(0));
            }
            std::int64_t d0 = attrInt("dim0", 0);
            std::int64_t d1 = attrInt("dim1", 1);
            bool ok0 = true;
            bool ok1 = true;
            std::size_t i0 = normalizeAxis(d0, x.dims.size(), ok0);
            std::size_t i1 = normalizeAxis(d1, x.dims.size(), ok1);
            if (!ok0 || !ok1) {
                error("SEMA010",
                      "transpose dims (" + std::to_string(d0) + ", " +
                          std::to_string(d1) + ") out of range for rank " +
                          std::to_string(x.dims.size()),
                      span);
                return TypeInfo::tensor(ShapeInfo::unknown(), dtypeOf(0));
            }
            std::swap(x.dims[i0], x.dims[i1]);
            return TypeInfo::tensor(x, dtypeOf(0));
        }
        case ShapeRule::Permute: {
            ShapeInfo x = shapeOf(0);
            const Value* dv = attrValue("dims");
            if (!dv || dv->kind != Value::Kind::List) {
                return TypeInfo::tensor(ShapeInfo::unknown(), dtypeOf(0));
            }
            if (!x.known || x.isScalar) {
                return TypeInfo::tensor(ShapeInfo::unknown(), dtypeOf(0));
            }
            if (dv->list.size() != x.dims.size()) {
                error("SEMA010",
                      "permute dims count " + std::to_string(dv->list.size()) +
                          " does not match tensor rank " +
                          std::to_string(x.dims.size()),
                      span);
                return TypeInfo::tensor(ShapeInfo::unknown(), dtypeOf(0));
            }
            std::vector<bool> seen(x.dims.size(), false);
            std::vector<Dim> outDims;
            outDims.reserve(x.dims.size());
            for (const Value& v : dv->list) {
                if (v.kind != Value::Kind::Int) {
                    error("SEMA010", "permute dims must be integers", span);
                    return TypeInfo::tensor(ShapeInfo::unknown(), dtypeOf(0));
                }
                bool ok = true;
                std::size_t idx = normalizeAxis(v.intValue, x.dims.size(), ok);
                if (!ok || seen[idx]) {
                    error("SEMA010",
                          "permute dims must be a valid permutation of 0.." +
                              std::to_string(x.dims.size() - 1),
                          span);
                    return TypeInfo::tensor(ShapeInfo::unknown(), dtypeOf(0));
                }
                seen[idx] = true;
                outDims.push_back(x.dims[idx]);
            }
            ShapeInfo out;
            out.known = true;
            out.isScalar = false;
            out.dims = outDims;
            return TypeInfo::tensor(out, dtypeOf(0));
        }
        case ShapeRule::Reduce: {
            ShapeInfo x = shapeOf(0);
            std::string dt = dtypeOf(0);
            bool keepdims = attrBool("keepdims", false);
            const Value* av = attrValue("axis");
            if (!x.known) return TypeInfo::tensor(ShapeInfo::unknown(), dt);
            if (av == nullptr) {
                if (keepdims && !x.isScalar) {
                    ShapeInfo out = x;
                    for (Dim& d : out.dims) d = Dim::literal(1);
                    return TypeInfo::tensor(out, dt);
                }
                return TypeInfo::tensor(ShapeInfo::scalar(), dt);
            }
            if (av->kind != Value::Kind::Int) {
                return TypeInfo::tensor(ShapeInfo::unknown(), dt);
            }
            if (x.isScalar) return TypeInfo::tensor(x, dt);
            bool ok = true;
            std::size_t ax =
                normalizeAxis(av->intValue, x.dims.size(), ok);
            if (!ok) {
                error("SEMA010",
                      "reduction axis " + std::to_string(av->intValue) +
                          " out of range for rank " +
                          std::to_string(x.dims.size()),
                      span);
                return TypeInfo::tensor(ShapeInfo::unknown(), dt);
            }
            ShapeInfo out = x;
            if (keepdims) {
                out.dims[ax] = Dim::literal(1);
            } else {
                out.dims.erase(out.dims.begin() +
                               static_cast<std::ptrdiff_t>(ax));
                out.isScalar = out.dims.empty();
            }
            return TypeInfo::tensor(out, dt);
        }
        case ShapeRule::Cast: {
            const Value* dv = attrValue("dtype");
            std::string dt = dtypeOf(0);
            if (dv && dv->kind == Value::Kind::String) dt = dv->stringValue;
            return TypeInfo::tensor(shapeOf(0), dt);
        }
        case ShapeRule::Unknown:
        default: {
            if (sig.returnType.kind == TypeInfo::Kind::Tensor) {
                return sig.returnType;
            }
            if (sig.returnType.kind == TypeInfo::Kind::Unknown) {
                return TypeInfo::tensor();
            }
            return sig.returnType;
        }
    }
}

// ---- imports --------------------------------------------------------------

void SemanticAnalyzer::registerImports() {
    for (const ImportedModule& im : options_.imports) {
        const Span importSpan = im.span;
        if (!im.alias.empty()) {
            if (importAliases_.count(im.alias)) {
                error("SEMA019",
                      "duplicate import alias '" + im.alias + "'", importSpan);
                continue;
            }
            importAliases_.insert(im.alias);
            Symbol aliasSym;
            aliasSym.name = im.alias;
            aliasSym.kind = SymbolKind::Namespace;
            aliasSym.type = TypeInfo::named(TypeInfo::Kind::Namespace, im.alias);
            aliasSym.detail = im.path;
            aliasSym.span = importSpan;
            if (!result_.symbols.define(aliasSym)) {
                error("SEMA002",
                      "import alias '" + im.alias +
                          "' conflicts with an existing declaration",
                      importSpan);
            }
        }
        if (!im.program) continue; // driver reports missing/unreadable imports
        SemanticOptions subOptions;
        subOptions.imports = im.imports;
        subOptions.requireModel = false;
        CheckedModule imported = analyze(*im.program, subOptions);
        if (!imported.ok()) {
            // Surface errors from imported modules, tagged with their path.
            for (const Diagnostic& d : imported.diagnostics.all()) {
                if (d.severity != Severity::Error &&
                    d.severity != Severity::Fatal) {
                    continue;
                }
                Diagnostic copy = d;
                if (copy.file.empty()) copy.file = im.path;
                result_.diagnostics.all().push_back(std::move(copy));
            }
        }
        std::vector<Symbol> globals = imported.symbols.globalSymbols();
        for (const Symbol& sym : globals) {
            if (sym.kind != SymbolKind::Attribute &&
                sym.kind != SymbolKind::Tensor && sym.kind != SymbolKind::Op &&
                sym.kind != SymbolKind::Graph) {
                continue;
            }
            if (!im.alias.empty()) {
                namespaceSymbols_[im.alias][sym.name] = sym;
                continue;
            }
            if (sym.kind == SymbolKind::Op) {
                auto oit = imported.ops.find(sym.name);
                if (oit != imported.ops.end()) {
                    if (ops_.count(sym.name)) {
                        error("SEMA002",
                              "imported op '" + sym.name +
                                  "' conflicts with an existing op",
                              sym.span);
                    } else {
                        ops_[sym.name] = oit->second;
                        result_.ops[sym.name] = oit->second;
                    }
                }
            }
            if (sym.kind == SymbolKind::Tensor) {
                auto tit = imported.tensors.find(sym.name);
                if (tit != imported.tensors.end()) {
                    result_.tensors[sym.name] = tit->second;
                }
            }
            if (!result_.symbols.define(sym)) {
                error("SEMA002",
                      "imported symbol '" + sym.name +
                          "' conflicts with an existing declaration",
                      sym.span);
            }
        }
        if (!im.alias.empty()) {
            for (const auto& kv : imported.ops) {
                namespaceOps_[im.alias][kv.first] = kv.second;
            }
        }
    }
}

// ---- model section --------------------------------------------------------

static TypeInfo valueType(const Value& v) {
    switch (v.kind) {
        case Value::Kind::Int: return TypeInfo::primitive(TypeInfo::Kind::Int);
        case Value::Kind::Float: return TypeInfo::primitive(TypeInfo::Kind::Float);
        case Value::Kind::Bool: return TypeInfo::primitive(TypeInfo::Kind::Bool);
        case Value::Kind::String:
        case Value::Kind::Identifier:
            return TypeInfo::primitive(TypeInfo::Kind::String);
        case Value::Kind::Shape: return TypeInfo::shapeType(v.shape);
        case Value::Kind::List: return TypeInfo::list(TypeInfo::unknown());
        case Value::Kind::Null: return TypeInfo::primitive(TypeInfo::Kind::Null);
        default: return TypeInfo::unknown();
    }
}

void SemanticAnalyzer::validateModelConfigEntry(const std::string& key,
                                                const Value& value,
                                                const Span& span) {
    static const std::set<std::string> positiveIntKeys = {
        "vocab_size", "vocab", "d_model", "hidden_size", "n_layers",
        "num_layers", "n_heads", "num_heads", "head_dim", "context_length",
        "max_seq_len", "intermediate_size", "ffn_size", "kv_heads",
        "num_kv_heads", "pad_id", "bos_id", "eos_id"};
    static const std::set<std::string> positiveFloatKeys = {
        "norm_eps", "rms_eps", "rope_theta", "rope_base", "initializer_range"};
    static const std::set<std::string> fractionKeys = {
        "dropout", "attention_dropout", "residual_dropout", "embed_dropout"};
    static const std::set<std::string> boolKeys = {
        "tie_embeddings", "tie_word_embeddings", "scale_embeddings",
        "use_bias"};
    static const std::set<std::string> enumKeys = {
        "activation", "precision", "norm_type", "rope_scaling"};
    static const std::set<std::string> stringKeys = {
        "name", "description", "version", "tokenizer", "tokenizer_path"};
    static const std::set<std::string> known = {
        "vocab_size", "vocab", "d_model", "hidden_size", "n_layers",
        "num_layers", "n_heads", "num_heads", "head_dim", "context_length",
        "max_seq_len", "intermediate_size", "ffn_size", "kv_heads",
        "num_kv_heads", "pad_id", "bos_id", "eos_id", "norm_eps", "rms_eps",
        "rope_theta", "rope_base", "initializer_range", "dropout",
        "attention_dropout", "residual_dropout", "embed_dropout",
        "tie_embeddings", "tie_word_embeddings", "scale_embeddings", "use_bias",
        "activation", "precision", "norm_type", "rope_scaling", "name",
        "description", "version", "tokenizer", "tokenizer_path"};

    if (positiveIntKeys.count(key)) {
        if (value.kind != Value::Kind::Int) {
            error("SEMA009",
                  "model attribute '" + key + "' must be an integer", span);
        } else if (value.intValue <= 0) {
            error("SEMA009",
                  "model attribute '" + key + "' must be positive, found " +
                      std::to_string(value.intValue),
                  span);
        }
        return;
    }
    if (positiveFloatKeys.count(key)) {
        if (value.kind != Value::Kind::Float && value.kind != Value::Kind::Int) {
            error("SEMA009",
                  "model attribute '" + key + "' must be numeric", span);
        } else if (value.asFloat() <= 0.0) {
            error("SEMA009",
                  "model attribute '" + key + "' must be positive", span);
        }
        return;
    }
    if (fractionKeys.count(key)) {
        if (value.kind != Value::Kind::Float && value.kind != Value::Kind::Int) {
            error("SEMA009",
                  "model attribute '" + key + "' must be numeric", span);
        } else if (value.asFloat() < 0.0 || value.asFloat() > 1.0) {
            error("SEMA009",
                  "model attribute '" + key + "' must be between 0 and 1",
                  span);
        }
        return;
    }
    if (boolKeys.count(key)) {
        if (value.kind != Value::Kind::Bool) {
            error("SEMA009",
                  "model attribute '" + key + "' must be bool", span);
        }
        return;
    }
    if (key == "activation") {
        std::string s = value.kind == Value::Kind::String
                            ? value.stringValue
                            : value.toString();
        valueInAllowed(s, {"relu", "gelu", "silu", "swiglu", "tanh"},
                       "model attribute 'activation'", result_.diagnostics,
                       span);
        return;
    }
    if (key == "precision") {
        std::string s = value.kind == Value::Kind::String
                            ? value.stringValue
                            : value.toString();
        valueInAllowed(s, {"f32", "f16", "bf16", "i8", "ternary"},
                       "model attribute 'precision'", result_.diagnostics,
                       span);
        return;
    }
    if (enumKeys.count(key) || stringKeys.count(key)) {
        if (value.kind != Value::Kind::String &&
            value.kind != Value::Kind::Identifier) {
            error("SEMA009",
                  "model attribute '" + key + "' must be a string", span);
        }
        return;
    }
    if (!known.count(key)) {
        warning("SEMA102",
                "unknown model attribute '" + key + "'", span);
    }
}

void SemanticAnalyzer::registerModel() {
    if (!program_.hasModel) {
        if (options_.requireModel) {
            error("SEMA021", "missing required 'model' section", program_.span);
        }
        return;
    }
    result_.modelName = program_.model.name;
    {
        Symbol ms;
        ms.name = program_.model.name;
        ms.kind = SymbolKind::Model;
        ms.type = TypeInfo::named(TypeInfo::Kind::Any, program_.model.name);
        ms.span = program_.model.span;
        if (!result_.symbols.define(ms)) {
            error("SEMA002",
                  "duplicate declaration of '" + program_.model.name + "'",
                  program_.model.span);
        }
    }
    std::set<std::string> seen;
    for (const Attribute& attr : program_.model.attributes) {
        if (seen.count(attr.name)) {
            error("SEMA006",
                  "duplicate attribute '" + attr.name + "' in model section",
                  attr.span);
            continue;
        }
        seen.insert(attr.name);
        if (!attr.value) continue;
        Value v;
        if (!tryEvalConst(*attr.value, v, true)) continue;
        if (v.kind == Value::Kind::Invalid || v.kind == Value::Kind::Raw) {
            error("SEMA004",
                  "model attribute '" + attr.name +
                      "' must be a constant value",
                  attr.span);
            continue;
        }
        validateModelConfigEntry(attr.name, v, attr.span);
        result_.modelConfig[attr.name] = v;
        Symbol cs;
        cs.name = attr.name;
        cs.kind = SymbolKind::Attribute;
        cs.type = valueType(v);
        cs.span = attr.span;
        cs.isConst = true;
        cs.hasConstValue = true;
        cs.constValue = v;
        if (!result_.symbols.define(cs)) {
            error("SEMA002",
                  "model attribute '" + attr.name +
                      "' conflicts with an existing declaration",
                  attr.span);
        }
    }
}

// ---- ops ------------------------------------------------------------------

void SemanticAnalyzer::registerUserOps() {
    for (const OpDecl& op : program_.ops) {
        if (ops_.count(op.name)) {
            error("SEMA002",
                  "duplicate op declaration '" + op.name + "'" +
                      (builtinOpRegistry().count(op.name)
                           ? " (conflicts with built-in op)"
                           : ""),
                  op.span);
            continue;
        }
        OpSignature sig;
        sig.name = op.name;
        sig.builtin = false;
        sig.span = op.span;
        std::set<std::string> paramNames;
        bool seenOptional = false;
        int requiredParams = 0;
        for (const OpParam& p : op.params) {
            if (paramNames.count(p.name)) {
                error("SEMA002",
                      "duplicate parameter '" + p.name + "' in op '" +
                          op.name + "'",
                      p.span);
                continue;
            }
            paramNames.insert(p.name);
            OpParamInfo info;
            info.name = p.name;
            info.optional = p.optional || p.defaultValue != nullptr;
            if (p.hasType) {
                info.type = typeFromTypeExpr(
                    p.type, false,
                    "parameter '" + p.name + "' of op '" + op.name + "'", true);
            }
            if (!info.optional && seenOptional) {
                error("SEMA009",
                      "required parameter '" + p.name +
                          "' cannot follow an optional parameter in op '" +
                          op.name + "'",
                      p.span);
            }
            if (!info.optional) ++requiredParams;
            if (info.optional) seenOptional = true;
            if (p.defaultValue) {
                OpAttributeInfo spec;
                spec.name = p.name;
                spec.type = info.type;
                Value v;
                if (!checkAttrValue(*p.defaultValue, spec, v,
                                    "default value for parameter '" + p.name +
                                        "' of op '" + op.name + "'")) {
                    // diagnostic emitted
                }
            }
            sig.params.push_back(std::move(info));
        }
        sig.minArgs = requiredParams;
        sig.maxArgs = static_cast<int>(sig.params.size());
        sig.variadic = false;
        std::set<std::string> attrNames;
        for (const OpAttributeDecl& a : op.attributes) {
            if (attrNames.count(a.name)) {
                error("SEMA006",
                      "duplicate attribute '" + a.name + "' in op '" + op.name +
                          "'",
                      a.span);
                continue;
            }
            attrNames.insert(a.name);
            OpAttributeInfo spec;
            spec.name = a.name;
            spec.required = a.defaultValue == nullptr;
            spec.hasDefault = a.defaultValue != nullptr;
            if (a.hasType) {
                spec.type = typeFromTypeExpr(
                    a.type, false,
                    "attribute '" + a.name + "' of op '" + op.name + "'", true);
            } else {
                spec.type = TypeInfo::unknown();
            }
            if (a.defaultValue) {
                Value v;
                if (checkAttrValue(*a.defaultValue, spec, v,
                                   "default value for attribute '" + a.name +
                                       "' of op '" + op.name + "'")) {
                    spec.defaultValue = v;
                }
            }
            sig.attributes.push_back(std::move(spec));
        }
        if (op.hasReturnType) {
            sig.returnType = typeFromTypeExpr(
                op.returnType, false, "return type of op '" + op.name + "'",
                true);
        } else {
            sig.returnType = TypeInfo::tensor();
        }
        sig.shapeRule = ShapeRule::Unknown;
        ops_[op.name] = sig;
        result_.ops[op.name] = sig;
        Symbol opSym;
        opSym.name = op.name;
        opSym.kind = SymbolKind::Op;
        opSym.type = TypeInfo::named(TypeInfo::Kind::Function, op.name);
        opSym.span = op.span;
        if (!result_.symbols.define(opSym)) {
            error("SEMA002",
                  "op '" + op.name + "' conflicts with an existing declaration",
                  op.span);
        }
    }
}

// ---- tensors --------------------------------------------------------------

void SemanticAnalyzer::declareTensorNames() {
    for (const TensorDecl& decl : program_.tensors) {
        if (ops_.count(decl.name)) {
            error("SEMA002",
                  "tensor '" + decl.name + "' conflicts with an op of the same name",
                  decl.span);
        }
        Symbol sym;
        sym.name = decl.name;
        sym.kind = SymbolKind::Tensor;
        sym.type = TypeInfo::tensor();
        sym.span = decl.span;
        sym.detail = "tensor";
        if (!result_.symbols.define(sym)) {
            error("SEMA002",
                  "duplicate declaration of '" + decl.name + "'", decl.span);
        }
    }
}

bool SemanticAnalyzer::validateInitExpr(const Expr& expr,
                                        std::string& description) {
    static const std::set<std::string> initializers = {
        "zeros", "ones", "empty", "eye", "identity", "normal",
        "uniform", "xavier", "xavier_uniform", "xavier_normal",
        "kaiming", "kaiming_uniform", "kaiming_normal", "he",
        "orthogonal", "default", "random", "rand"};
    if (expr.kind == Expr::Kind::Ident) {
        if (!initializers.count(expr.name)) {
            error("SEMA009", "unknown tensor initializer '" + expr.name + "'",
                  expr.span);
            return false;
        }
        description = expr.name;
        return true;
    }
    if (expr.kind == Expr::Kind::StringLit) {
        description = expr.stringValue;
        return true;
    }
    if (expr.kind == Expr::Kind::Call) {
        if (!expr.base || expr.base->kind != Expr::Kind::Ident) {
            error("SEMA009", "initializer call must name an initializer",
                  expr.span);
            return false;
        }
        const std::string& name = expr.base->name;
        if (!initializers.count(name)) {
            error("SEMA009", "unknown tensor initializer '" + name + "'",
                  expr.span);
            return false;
        }
        std::size_t minArgs = 0;
        std::size_t maxArgs = 0;
        if (name == "normal" || name == "uniform") {
            maxArgs = 2;
        } else if (name == "eye" || name == "identity") {
            maxArgs = 2;
        } else if (name == "xavier" || name == "xavier_uniform" ||
                   name == "xavier_normal" || name == "kaiming" ||
                   name == "kaiming_uniform" || name == "kaiming_normal" ||
                   name == "he" || name == "orthogonal") {
            maxArgs = 1;
        }
        std::size_t count = 0;
        for (const CallArg& arg : expr.args) {
            if (!arg.name.empty()) {
                error("SEMA009",
                      "initializer '" + name + "' does not accept named arguments",
                      arg.span);
            }
            ++count;
            if (!arg.value) continue;
            bool ok = false;
            Value v = tryEvalConst(*arg.value, ok, true);
            if (!ok) continue;
            if (v.kind != Value::Kind::Int && v.kind != Value::Kind::Float) {
                error("SEMA009",
                      "initializer arguments for '" + name +
                          "' must be numeric constants",
                      arg.value->span);
            }
        }
        if (count < minArgs || count > maxArgs) {
            error("SEMA009",
                  "initializer '" + name + "' expects " +
                      std::to_string(minArgs) + " to " +
                      std::to_string(maxArgs) + " argument(s), got " +
                      std::to_string(count),
                  expr.span);
            return false;
        }
        description = describeExpr(expr);
        return true;
    }
    error("SEMA009", "initializer must be an identifier or call", expr.span);
    return false;
}

void SemanticAnalyzer::checkTensor(const TensorDecl& decl) {
    if (result_.tensors.count(decl.name)) return; // duplicate already reported
    TensorInfo info;
    info.name = decl.name;
    info.span = decl.span;

    static const std::set<std::string> knownAttrs = {
        "dtype", "shape", "init", "trainable", "requires_grad", "frozen",
        "tied_to", "quant", "group_size", "layout", "scale", "axis", "data",
        "description", "min_value", "max_value", "device"};

    std::set<std::string> seen;
    bool hasShapeAttr = false;
    ShapeInfo attrShape;
    bool hasDTypeAttr = false;
    std::string dtypeAttr;
    std::string tiedTo;
    bool trainableSet = false;
    bool requiresGradSet = false;
    bool trainableVal = true;
    bool requiresGradVal = false;
    bool frozenSet = false;
    bool frozenVal = false;

    for (const Attribute& attr : decl.attributes) {
        if (seen.count(attr.name)) {
            error("SEMA006",
                  "duplicate attribute '" + attr.name + "' on tensor '" +
                      decl.name + "'",
                  attr.span);
            continue;
        }
        seen.insert(attr.name);
        if (!attr.value) continue;
        const Expr& ev = *attr.value;
        if (!knownAttrs.count(attr.name)) {
            warning("SEMA103",
                    "unknown attribute '" + attr.name + "' on tensor '" +
                        decl.name + "'",
                    attr.span);
            continue;
        }
        if (attr.name == "dtype") {
            std::string raw;
            if (ev.kind == Expr::Kind::Ident) {
                raw = ev.name;
            } else if (ev.kind == Expr::Kind::StringLit) {
                raw = ev.stringValue;
            } else {
                error("SEMA009",
                      "tensor 'dtype' attribute must be a dtype name or string",
                      attr.span);
                continue;
            }
            std::string norm;
            if (!isKnownDType(raw, &norm)) {
                error("SEMA013",
                      "unknown dtype '" + raw + "' on tensor '" + decl.name +
                          "'",
                      attr.span);
                continue;
            }
            hasDTypeAttr = true;
            dtypeAttr = norm;
            info.attributes["dtype"] = Value::makeString(norm);
        } else if (attr.name == "shape") {
            ShapeInfo sh;
            if (shapeFromAttrExpr(ev, sh, false,
                                  "tensor '" + decl.name + "' shape")) {
                hasShapeAttr = true;
                attrShape = sh;
                info.attributes["shape"] = Value::makeShape(sh);
            }
        } else if (attr.name == "init") {
            std::string desc;
            if (validateInitExpr(ev, desc)) {
                info.init = desc;
                info.attributes["init"] = Value::makeString(desc);
            }
        } else if (attr.name == "trainable" || attr.name == "requires_grad" ||
                   attr.name == "frozen") {
            bool ok = false;
            Value v = tryEvalConst(ev, ok, true);
            if (!ok) continue;
            if (v.kind != Value::Kind::Bool) {
                error("SEMA009",
                      "tensor attribute '" + attr.name + "' must be bool",
                      attr.span);
                continue;
            }
            if (attr.name == "trainable") {
                trainableSet = true;
                trainableVal = v.boolValue;
            } else if (attr.name == "requires_grad") {
                requiresGradSet = true;
                requiresGradVal = v.boolValue;
            } else {
                frozenSet = true;
                frozenVal = v.boolValue;
            }
            info.attributes[attr.name] = v;
        } else if (attr.name == "tied_to") {
            std::string target;
            if (ev.kind == Expr::Kind::Ident) {
                target = ev.name;
            } else if (ev.kind == Expr::Kind::StringLit) {
                target = ev.stringValue;
            } else {
                error("SEMA009",
                      "tensor 'tied_to' attribute must be a tensor name or string",
                      attr.span);
                continue;
            }
            if (target == decl.name) {
                error("SEMA009",
                      "tensor '" + decl.name + "' cannot be tied to itself",
                      attr.span);
                continue;
            }
            const Symbol* targetSym = result_.symbols.lookup(target);
            if (!targetSym || targetSym->kind != SymbolKind::Tensor) {
                error("SEMA003",
                      "tensor '" + decl.name + "' is tied to unknown tensor '" +
                          target + "'",
                      attr.span);
                continue;
            }
            tiedTo = target;
            info.attributes["tied_to"] = Value::makeString(target);
        } else if (attr.name == "data" || attr.name == "description" ||
                   attr.name == "layout" || attr.name == "quant" ||
                   attr.name == "device") {
            if (ev.kind == Expr::Kind::Ident) {
                info.attributes[attr.name] = Value::makeString(ev.name);
            } else if (ev.kind == Expr::Kind::StringLit) {
                info.attributes[attr.name] = Value::makeString(ev.stringValue);
            } else {
                bool ok = false;
                Value v = tryEvalConst(ev, ok, false);
                if (!ok) {
                    error("SEMA009",
                          "tensor attribute '" + attr.name +
                              "' must be a string or identifier",
                          attr.span);
                    continue;
                }
                info.attributes[attr.name] = v;
            }
        } else {
            bool ok = false;
            Value v = tryEvalConst(ev, ok, true);
            if (!ok) continue;
            if (v.kind != Value::Kind::Int && v.kind != Value::Kind::Float &&
                v.kind != Value::Kind::Bool) {
                error("SEMA009",
                      "tensor attribute '" + attr.name + "' must be a scalar",
                      attr.span);
                continue;
            }
            info.attributes[attr.name] = v;
        }
    }

    // Resolve declared type.
    ShapeInfo shape = ShapeInfo::unknown();
    bool haveShape = false;
    std::string dtype;
    if (decl.hasType) {
        if (decl.type.kind == TypeExpr::Kind::Shape) {
            if (evalShapeDims(decl.type.dims, shape, false, false,
                              "tensor '" + decl.name + "' shape", true)) {
                haveShape = true;
            } else {
                haveShape = true;
            }
            if (!decl.type.name.empty()) {
                std::string norm;
                if (isKnownDType(decl.type.name, &norm)) {
                    dtype = norm;
                } else if (isScalarTypeName(decl.type.name)) {
                    dtype = lowerString(decl.type.name);
                } else {
                    error("SEMA013",
                          "unknown dtype '" + decl.type.name + "' on tensor '" +
                              decl.name + "'",
                          decl.type.span);
                }
            }
        } else {
            std::string low = lowerString(decl.type.name);
            std::string norm;
            if (isScalarTypeName(low)) {
                shape = ShapeInfo::scalar();
                haveShape = true;
                if (low == "int") dtype = "i32";
                else if (low == "float") dtype = "f32";
                else if (low == "scalar") dtype = "";
                else dtype = low;
            } else if (low == "tensor") {
                haveShape = false;
            } else if (isKnownDType(decl.type.name, &norm)) {
                dtype = norm;
            } else {
                error("SEMA013",
                      "unknown type or dtype '" + decl.type.name +
                          "' on tensor '" + decl.name + "'",
                      decl.type.span);
            }
        }
    }
    if (hasShapeAttr) {
        if (haveShape) {
            if (shape.known && attrShape.known && !shape.sameAs(attrShape)) {
                error("SEMA010",
                      "tensor '" + decl.name +
                          "' shape attribute " + attrShape.toString() +
                          " conflicts with declared shape " +
                          shape.toString(),
                      decl.span);
            }
        } else {
            shape = attrShape;
            haveShape = true;
        }
    }
    if (!haveShape) {
        error("SEMA014",
              "tensor '" + decl.name +
                  "' requires a shape (e.g. [128, 64] or shape[...])",
              decl.span);
        shape = ShapeInfo::unknown();
    }
    if (hasDTypeAttr) {
        if (!dtype.empty() && dtype != dtypeAttr) {
            error("SEMA009",
                  "tensor '" + decl.name + "' dtype attribute '" + dtypeAttr +
                      "' conflicts with declared dtype '" + dtype + "'",
                  decl.span);
        }
        dtype = dtypeAttr;
    }
    if (dtype.empty()) dtype = "f32";

    if (tiedTo.empty() && !decl.attributes.empty()) {
        // nothing
    }
    if (!tiedTo.empty()) {
        auto tit = result_.tensors.find(tiedTo);
        if (tit != result_.tensors.end()) {
            tit->second.used = true;
            if (shape.known && tit->second.type.shape.known &&
                !shape.sameAs(tit->second.type.shape)) {
                error("SEMA010",
                      "tensor '" + decl.name + "' shape " +
                          shape.toString() + " does not match tied tensor '" +
                          tiedTo + "' shape " +
                          tit->second.type.shape.toString(),
                      decl.span);
            }
        }
    }

    info.type = TypeInfo::tensor(shape, dtype);
    info.dtype = dtype;
    bool trainable = trainableSet ? trainableVal
                                  : (requiresGradSet ? requiresGradVal : true);
    if (trainableSet && requiresGradSet && trainableVal != requiresGradVal) {
        error("SEMA009",
              "tensor '" + decl.name +
                  "' attributes 'trainable' and 'requires_grad' disagree",
              decl.span);
    }
    if (frozenSet && frozenVal) {
        if (trainableSet && trainableVal) {
            error("SEMA009",
                  "tensor '" + decl.name +
                      "' cannot be both frozen and trainable",
                  decl.span);
        }
        trainable = false;
        info.frozen = true;
    }
    info.trainable = trainable;
    info.attributes["shape"] = Value::makeShape(shape);
    info.attributes["dtype"] = Value::makeString(dtype);
    info.attributes["trainable"] = Value::makeBool(trainable);
    info.attributes["frozen"] = Value::makeBool(info.frozen);

    result_.tensors[decl.name] = info;
    Symbol sym;
    sym.name = decl.name;
    sym.kind = SymbolKind::Tensor;
    sym.type = info.type;
    sym.span = decl.span;
    sym.detail = "tensor";
    if (!result_.symbols.updateLocal(sym)) {
        result_.symbols.define(sym);
    }
}

void SemanticAnalyzer::checkTensors() {
    declareTensorNames();
    for (const TensorDecl& decl : program_.tensors) {
        checkTensor(decl);
    }
}

// ---- statements -----------------------------------------------------------

void SemanticAnalyzer::checkStmt(const Stmt& stmt, bool inLoop) {
    switch (stmt.kind) {
        case Stmt::Kind::Let: {
            TypeInfo t = TypeInfo::unknown();
            bool hasValue = stmt.value != nullptr;
            if (hasValue) t = checkExpr(*stmt.value);
            Symbol s;
            s.name = stmt.name;
            s.kind = SymbolKind::Local;
            s.type = t;
            s.span = stmt.span;
            s.isConst = stmt.isConst;
            if (hasValue) {
                bool ok = false;
                Value v = tryEvalConst(*stmt.value, ok, false);
                if (ok) {
                    s.hasConstValue = true;
                    s.constValue = v;
                }
            }
            if (!result_.symbols.define(s)) {
                error("SEMA002",
                      "duplicate declaration of '" + stmt.name + "'", stmt.span);
            }
            break;
        }
        case Stmt::Kind::Assign: {
            TypeInfo valueTypeInfo =
                stmt.value ? checkExpr(*stmt.value) : TypeInfo::unknown();
            if (!stmt.target || stmt.target->kind != Expr::Kind::Ident) {
                error("SEMA017", "assignment target must be a variable name",
                      stmt.span);
                break;
            }
            const Symbol* sym = result_.symbols.lookup(stmt.target->name);
            if (!sym) {
                error("SEMA003",
                      "assignment to undeclared variable '" +
                          stmt.target->name + "'",
                      stmt.target->span);
                break;
            }
            if (sym->isConst) {
                error("SEMA017",
                      "cannot assign to constant '" + stmt.target->name + "'",
                      stmt.span);
                break;
            }
            if (!assignable(sym->type, valueTypeInfo)) {
                error("SEMA004",
                      "cannot assign value of type " +
                          valueTypeInfo.toString() + " to '" +
                          stmt.target->name + "' of type " +
                          sym->type.toString(),
                      stmt.span);
            }
            break;
        }
        case Stmt::Kind::Expr:
            if (stmt.expr) checkExpr(*stmt.expr);
            break;
        case Stmt::Kind::Return:
            if (stmt.expr) checkExpr(*stmt.expr);
            break;
        case Stmt::Kind::If: {
            if (stmt.condition) {
                expectBoolExpr(*stmt.condition, "if condition");
            }
            if (stmt.thenStmt) {
                result_.symbols.pushScope("if");
                checkStmt(*stmt.thenStmt, inLoop);
                result_.symbols.popScope();
            }
            if (stmt.elseStmt) {
                result_.symbols.pushScope("else");
                checkStmt(*stmt.elseStmt, inLoop);
                result_.symbols.popScope();
            }
            break;
        }
        case Stmt::Kind::While: {
            if (stmt.condition) {
                expectBoolExpr(*stmt.condition, "while condition");
            }
            if (stmt.body) {
                result_.symbols.pushScope("while");
                checkStmt(*stmt.body, true);
                result_.symbols.popScope();
            }
            break;
        }
        case Stmt::Kind::For: {
            TypeInfo iter = stmt.iterable
                                ? checkExpr(*stmt.iterable)
                                : TypeInfo::unknown();
            TypeInfo elem = TypeInfo::unknown();
            if (iter.kind == TypeInfo::Kind::List ||
                iter.kind == TypeInfo::Kind::Tuple) {
                if (!iter.elements.empty()) {
                    elem = iter.elements[0];
                } else if (iter.kind == TypeInfo::Kind::List) {
                    elem = TypeInfo::unknown();
                }
            } else if (iter.kind == TypeInfo::Kind::String) {
                elem = stringType();
            } else if (iter.kind != TypeInfo::Kind::Unknown &&
                       iter.kind != TypeInfo::Kind::Any &&
                       iter.kind != TypeInfo::Kind::Error) {
                error("SEMA004",
                      "for loop iterable must be a list, tuple, or string, found " +
                          iter.toString(),
                      stmt.iterable ? stmt.iterable->span : stmt.span);
            }
            result_.symbols.pushScope("for");
            Symbol var;
            var.name = stmt.loopVar;
            var.kind = SymbolKind::Local;
            var.type = elem;
            var.span = stmt.span;
            if (!result_.symbols.define(var)) {
                error("SEMA002",
                      "duplicate loop variable '" + stmt.loopVar + "'",
                      stmt.span);
            }
            if (stmt.body) checkStmt(*stmt.body, true);
            result_.symbols.popScope();
            break;
        }
        case Stmt::Kind::Block: {
            result_.symbols.pushScope("block");
            for (const StmtPtr& s : stmt.statements) {
                if (s) checkStmt(*s, inLoop);
            }
            result_.symbols.popScope();
            break;
        }
    }
}

void SemanticAnalyzer::checkStmtList(const std::vector<StmtPtr>& stmts,
                                     bool inLoop) {
    for (const StmtPtr& s : stmts) {
        if (s) checkStmt(*s, inLoop);
    }
}

// ---- graphs ---------------------------------------------------------------

void SemanticAnalyzer::checkGraphs() {
    for (const GraphDecl& decl : program_.graphs) {
        Symbol gs;
        gs.name = decl.name;
        gs.kind = SymbolKind::Graph;
        gs.type = TypeInfo::named(TypeInfo::Kind::Function, decl.name);
        gs.span = decl.span;
        if (!result_.symbols.define(gs)) {
            error("SEMA002",
                  "duplicate declaration of '" + decl.name + "'", decl.span);
            continue;
        }
        if (result_.graphs.count(decl.name)) continue;
        checkGraph(decl);
    }
}

void SemanticAnalyzer::checkGraph(const GraphDecl& decl) {
    GraphInfo info;
    info.name = decl.name;
    info.span = decl.span;
    result_.symbols.pushScope("graph " + decl.name);

    auto applyIOAttrs = [&](const GraphIO& io, TypeInfo& type) {
        std::set<std::string> seen;
        for (const Attribute& attr : io.attributes) {
            if (seen.count(attr.name)) {
                error("SEMA006",
                      "duplicate attribute '" + attr.name + "' on graph ' " +
                          (io.direction == GraphIO::Direction::Input
                               ? "input"
                               : "output") +
                          " " + io.name + "'",
                      attr.span);
                continue;
            }
            seen.insert(attr.name);
            if (!attr.value) continue;
            if (attr.name == "dtype") {
                std::string raw;
                if (attr.value->kind == Expr::Kind::Ident) {
                    raw = attr.value->name;
                } else if (attr.value->kind == Expr::Kind::StringLit) {
                    raw = attr.value->stringValue;
                } else {
                    error("SEMA009",
                          "graph I/O dtype attribute must be a dtype name or string",
                          attr.span);
                    continue;
                }
                std::string norm;
                if (!isKnownDType(raw, &norm)) {
                    error("SEMA013",
                          "unknown dtype '" + raw + "' on graph I/O '" +
                              io.name + "'",
                          attr.span);
                    continue;
                }
                if (type.kind == TypeInfo::Kind::Tensor) {
                    type.name = norm;
                } else if (type.kind == TypeInfo::Kind::Unknown) {
                    type = TypeInfo::tensor(ShapeInfo::unknown(), norm);
                } else {
                    error("SEMA009",
                          "dtype attribute is only valid on tensor graph I/O",
                          attr.span);
                }
            } else if (attr.name == "shape") {
                ShapeInfo sh;
                if (shapeFromAttrExpr(*attr.value, sh, false,
                                      "graph I/O '" + io.name + "' shape")) {
                    std::string dt = type.name;
                    type = TypeInfo::tensor(sh, dt);
                }
            } else {
                warning("SEMA103",
                        "unknown attribute '" + attr.name +
                            "' on graph I/O '" + io.name + "'",
                        attr.span);
            }
        }
    };

    std::set<std::string> inputNames;
    std::set<std::string> nodeNames;
    std::set<std::string> outputNames;

    // Pass 1: inputs.
    for (const GraphIO& io : decl.ios) {
        if (io.direction != GraphIO::Direction::Input) continue;
        if (!inputNames.insert(io.name).second) {
            error("SEMA002",
                  "duplicate graph input '" + io.name + "' in graph '" +
                      decl.name + "'",
                  io.span);
            continue;
        }
        TypeInfo t = TypeInfo::tensor();
        if (io.hasType) {
            t = typeFromTypeExpr(io.type, true,
                                 "graph input '" + io.name + "'", true);
        }
        applyIOAttrs(io, t);
        Symbol s;
        s.name = io.name;
        s.kind = SymbolKind::Input;
        s.type = t;
        s.span = io.span;
        if (!result_.symbols.define(s)) {
            error("SEMA002",
                  "duplicate graph input '" + io.name + "'", io.span);
        }
        info.inputs.push_back({io.name, t, io.span});
    }

    // Pass 2: nodes in declaration order (use-before-definition is rejected).
    for (const GraphNode& node : decl.nodes) {
        if (!nodeNames.insert(node.name).second) {
            error("SEMA002",
                  "duplicate graph node '" + node.name + "' in graph '" +
                      decl.name + "'",
                  node.span);
            continue;
        }
        if (inputNames.count(node.name)) {
            error("SEMA002",
                  "graph node '" + node.name +
                      "' conflicts with a graph input of the same name",
                  node.span);
            continue;
        }
        if (const Symbol* existing = result_.symbols.lookupLocal(node.name)) {
            if (existing->kind == SymbolKind::Input ||
                existing->kind == SymbolKind::Node) {
                error("SEMA002",
                      "duplicate graph value '" + node.name + "'", node.span);
                continue;
            }
        }
        TypeInfo t = node.value ? checkExpr(*node.value) : TypeInfo::error();
        if (t.kind != TypeInfo::Kind::Tensor &&
            t.kind != TypeInfo::Kind::Int && t.kind != TypeInfo::Kind::Float &&
            t.kind != TypeInfo::Kind::Bool &&
            t.kind != TypeInfo::Kind::Unknown &&
            t.kind != TypeInfo::Kind::Any && t.kind != TypeInfo::Kind::Error) {
            error("SEMA015",
                  "graph node '" + node.name +
                      "' must produce a tensor or scalar, found " +
                      t.toString(),
                  node.span);
        }
        std::string opName;
        if (node.value && node.value->kind == Expr::Kind::Call &&
            node.value->base) {
            if (node.value->base->kind == Expr::Kind::Ident) {
                opName = node.value->base->name;
            } else if (node.value->base->kind == Expr::Kind::Member &&
                       node.value->base->base &&
                       node.value->base->base->kind == Expr::Kind::Ident) {
                opName = node.value->base->base->name + "." +
                         node.value->base->name;
            }
        }
        Symbol s;
        s.name = node.name;
        s.kind = SymbolKind::Node;
        s.type = t;
        s.span = node.span;
        result_.symbols.define(s); // duplicate already handled above
        GraphNodeInfo ni;
        ni.name = node.name;
        ni.type = t;
        ni.opName = opName;
        ni.span = node.span;
        info.nodes.push_back(std::move(ni));
    }

    // Pass 3: outputs (may wire to inputs/nodes declared earlier).
    for (const GraphIO& io : decl.ios) {
        if (io.direction != GraphIO::Direction::Output) continue;
        if (!outputNames.insert(io.name).second) {
            error("SEMA002",
                  "duplicate graph output '" + io.name + "' in graph '" +
                      decl.name + "'",
                  io.span);
            continue;
        }
        TypeInfo declaredType = TypeInfo::tensor();
        bool hasDeclaredType = io.hasType;
        if (hasDeclaredType) {
            declaredType = typeFromTypeExpr(
                io.type, true, "graph output '" + io.name + "'", true);
        }
        applyIOAttrs(io, declaredType);
        bool hasActual = false;
        TypeInfo actualType = TypeInfo::unknown();
        if (io.source) {
            actualType = checkExpr(*io.source);
            hasActual = true;
        } else {
            const Symbol* producer = result_.symbols.lookupLocal(io.name);
            if (producer &&
                (producer->kind == SymbolKind::Input ||
                 producer->kind == SymbolKind::Node)) {
                actualType = producer->type;
                hasActual = true;
            } else {
                error("SEMA015",
                      "graph output '" + io.name +
                          "' has no source expression '= expr' and no matching input or node",
                      io.span);
            }
        }
        TypeInfo finalType = actualType;
        if (hasDeclaredType) {
            if (hasActual && !assignable(declaredType, actualType) &&
                !assignable(actualType, declaredType)) {
                error("SEMA015",
                      "graph output '" + io.name + "' type mismatch: declared " +
                          declaredType.toString() + ", wired value has " +
                          actualType.toString(),
                      io.span);
            }
            finalType = declaredType;
        } else if (!hasActual) {
            finalType = TypeInfo::unknown();
        }
        info.outputs.push_back({io.name, finalType, io.span});
    }

    // Pass 4: validate output wiring for outputs declared without explicit
    // source but matching an output-name node exists only implicitly above.
    bool hasOutput = false;
    for (const GraphIO& io : decl.ios) {
        if (io.direction == GraphIO::Direction::Output) hasOutput = true;
    }
    if (!hasOutput) {
        warning("SEMA105", "graph '" + decl.name + "' has no outputs", decl.span);
    }

    result_.symbols.popScope();
    result_.graphs[decl.name] = std::move(info);
}

// ---- training -------------------------------------------------------------

void SemanticAnalyzer::validateTrainAttribute(const Attribute& attr,
                                              bool& sawDataset,
                                              bool& sawEpochs,
                                              bool& sawBatchSize, bool& sawLr,
                                              std::set<std::string>& seen) {
    const std::string& key = attr.name;
    if (seen.count(key)) {
        error("SEMA006",
              "duplicate attribute '" + key + "' in train section", attr.span);
        return;
    }
    seen.insert(key);
    if (!attr.value) return;
    const Expr& ev = *attr.value;

    auto getEnum = [&](const std::vector<std::string>& allowed) {
        std::string s;
        if (ev.kind == Expr::Kind::Ident) {
            s = ev.name;
        } else if (ev.kind == Expr::Kind::StringLit) {
            s = ev.stringValue;
        } else {
            error("SEMA018",
                  "train attribute '" + key +
                      "' must be an identifier or string",
                  attr.span);
            result_.trainConfig[key] = Value::makeIdentifier(describeExpr(ev));
            return;
        }
        if (valueInAllowed(s, allowed, "train attribute '" + key + "'",
                           result_.diagnostics, attr.span)) {
            result_.trainConfig[key] = Value::makeString(s);
        }
    };

    auto getString = [&]() -> std::string {
        if (ev.kind == Expr::Kind::StringLit) return ev.stringValue;
        if (ev.kind == Expr::Kind::Ident) return ev.name;
        error("SEMA018",
              "train attribute '" + key + "' must be a string", attr.span);
        return std::string();
    };

    auto getInt = [&](std::int64_t& out) -> bool {
        bool ok = false;
        Value v = tryEvalConst(ev, ok, true);
        if (!ok) return false;
        if (v.kind != Value::Kind::Int) {
            error("SEMA018",
                  "train attribute '" + key + "' must be an integer",
                  attr.span);
            return false;
        }
        out = v.intValue;
        return true;
    };

    auto getFloat = [&](double& out) -> bool {
        bool ok = false;
        Value v = tryEvalConst(ev, ok, true);
        if (!ok) return false;
        if (v.kind == Value::Kind::Int) {
            out = static_cast<double>(v.intValue);
            return true;
        }
        if (v.kind != Value::Kind::Float) {
            error("SEMA018",
                  "train attribute '" + key + "' must be numeric", attr.span);
            return false;
        }
        out = v.floatValue;
        return true;
    };

    auto getBool = [&](bool& out) -> bool {
        bool ok = false;
        Value v = tryEvalConst(ev, ok, true);
        if (!ok) return false;
        if (v.kind != Value::Kind::Bool) {
            error("SEMA018",
                  "train attribute '" + key + "' must be bool", attr.span);
            return false;
        }
        out = v.boolValue;
        result_.trainConfig[key] = v;
        return true;
    };

    if (key == "dataset" || key == "val_dataset" || key == "checkpoint" ||
        key == "output" || key == "save_path" || key == "device" ||
        key == "log_dir") {
        std::string s = getString();
        if (key == "dataset") {
            if (s.empty()) {
                error("SEMA018",
                      "train attribute 'dataset' must not be empty", attr.span);
            } else {
                sawDataset = true;
            }
        }
        result_.trainConfig[key] = Value::makeString(s);
        return;
    }
    if (key == "epochs" || key == "batch_size" || key == "warmup" ||
        key == "seed" || key == "gradient_accumulation" ||
        key == "max_steps" || key == "log_every" || key == "eval_every" ||
        key == "save_every" || key == "num_workers" || key == "threads") {
        std::int64_t v = 0;
        if (!getInt(v)) return;
        if (key == "epochs") {
            if (v <= 0) {
                error("SEMA018",
                      "train attribute 'epochs' must be positive, found " +
                          std::to_string(v),
                      attr.span);
            } else {
                sawEpochs = true;
            }
        } else if (key == "batch_size") {
            if (v <= 0) {
                error("SEMA018",
                      "train attribute 'batch_size' must be positive, found " +
                          std::to_string(v),
                      attr.span);
            } else {
                sawBatchSize = true;
            }
        } else if (key == "seed") {
            if (v < 0) {
                error("SEMA018",
                      "train attribute 'seed' must be >= 0", attr.span);
            }
        } else if (key == "gradient_accumulation") {
            if (v < 1) {
                error("SEMA018",
                      "train attribute 'gradient_accumulation' must be >= 1",
                      attr.span);
            }
        } else if (key == "warmup" || key == "max_steps" ||
                   key == "save_every") {
            if (v < 0) {
                error("SEMA018",
                      "train attribute '" + key + "' must be >= 0", attr.span);
            }
        } else if (key == "log_every" || key == "eval_every") {
            if (v < 1) {
                error("SEMA018",
                      "train attribute '" + key + "' must be >= 1", attr.span);
            }
        } else if (key == "num_workers") {
            if (v < 0) {
                error("SEMA018",
                      "train attribute 'num_workers' must be >= 0", attr.span);
            }
        } else if (key == "threads") {
            if (v < 1) {
                error("SEMA018",
                      "train attribute 'threads' must be >= 1", attr.span);
            }
        }
        result_.trainConfig[key] = Value::makeInt(v);
        return;
    }
    if (key == "lr" || key == "learning_rate" || key == "weight_decay" ||
        key == "grad_clip" || key == "momentum" || key == "eval_split" ||
        key == "beta1" || key == "beta2" || key == "epsilon" ||
        key == "label_smoothing") {
        double v = 0.0;
        if (!getFloat(v)) return;
        if (key == "lr" || key == "learning_rate") {
            if (!(v > 0.0 && v < 1.0)) {
                error("SEMA018",
                      "train attribute '" + key +
                          "' must be in (0, 1), found " + Value::makeFloat(v).toString(),
                      attr.span);
            } else if (key == "lr") {
                sawLr = true;
            } else {
                sawLr = true;
            }
        } else if (key == "weight_decay" || key == "grad_clip") {
            if (v < 0.0) {
                error("SEMA018",
                      "train attribute '" + key + "' must be >= 0", attr.span);
            }
        } else if (key == "momentum" || key == "beta1" || key == "beta2") {
            if (v < 0.0 || v >= 1.0) {
                error("SEMA018",
                      "train attribute '" + key + "' must be in [0, 1)",
                      attr.span);
            }
        } else if (key == "eval_split" || key == "label_smoothing") {
            if (v < 0.0 || v > 1.0) {
                error("SEMA018",
                      "train attribute '" + key + "' must be in [0, 1]",
                      attr.span);
            }
        } else if (key == "epsilon") {
            if (v <= 0.0) {
                error("SEMA018",
                      "train attribute 'epsilon' must be positive", attr.span);
            }
        }
        result_.trainConfig[key] = Value::makeFloat(v);
        return;
    }
    if (key == "optimizer") {
        getEnum({"sgd", "adam", "adamw", "rmsprop", "adagrad", "lamb"});
        return;
    }
    if (key == "schedule" || key == "lr_schedule") {
        getEnum({"constant", "linear", "cosine", "exponential", "step",
                 "cosine_warmup"});
        return;
    }
    if (key == "loss") {
        getEnum({"cross_entropy", "mse", "nll", "mse_loss", "nll_loss"});
        return;
    }
    if (key == "precision") {
        getEnum({"f32", "f16", "bf16", "i8", "ternary"});
        return;
    }
    if (key == "shuffle" || key == "amp" || key == "gradient_checkpointing" ||
        key == "deterministic") {
        bool v = false;
        getBool(v);
        return;
    }
    if (key == "freeze" || key == "frozen_tensors" || key == "trainable") {
        if (ev.kind != Expr::Kind::List && ev.kind != Expr::Kind::Tuple) {
            error("SEMA018",
                  "train attribute '" + key +
                      "' must be a list of tensor names",
                  attr.span);
            return;
        }
        Value list;
        list.kind = Value::Kind::List;
        for (const ExprPtr& elem : ev.elements) {
            if (!elem) continue;
            std::string target;
            if (elem->kind == Expr::Kind::Ident) {
                target = elem->name;
            } else if (elem->kind == Expr::Kind::StringLit) {
                target = elem->stringValue;
            } else {
                error("SEMA018",
                      "'" + key + "' entries must be tensor names", elem->span);
                continue;
            }
            const Symbol* sym = result_.symbols.lookup(target);
            if (!sym || sym->kind != SymbolKind::Tensor) {
                error("SEMA003",
                      "train attribute '" + key +
                          "' references unknown tensor '" + target + "'",
                      elem->span);
            } else {
                auto it = result_.tensors.find(target);
                if (it != result_.tensors.end()) it->second.used = true;
                list.list.push_back(Value::makeString(target));
            }
        }
        result_.trainConfig[key] = std::move(list);
        return;
    }
    if (key == "train_graph" || key == "graph") {
        std::string g = getString();
        if (!g.empty()) {
            const Symbol* sym = result_.symbols.lookup(g);
            if (!sym || sym->kind != SymbolKind::Graph) {
                error("SEMA003",
                      "train attribute '" + key +
                          "' references unknown graph '" + g + "'",
                      attr.span);
            }
        }
        result_.trainConfig[key] = Value::makeString(g);
        return;
    }
    warning("SEMA104", "unknown training attribute '" + key + "'", attr.span);
    bool ok = false;
    Value v = tryEvalConst(ev, ok, false);
    if (ok) result_.trainConfig[key] = v;
}

void SemanticAnalyzer::checkTrain() {
    if (!program_.hasTrain) return;
    Symbol ts;
    ts.name = program_.train.name.empty() ? std::string("train")
                                          : program_.train.name;
    ts.kind = SymbolKind::Train;
    ts.type = TypeInfo::named(TypeInfo::Kind::Any, ts.name);
    ts.span = program_.train.span;
    if (!result_.symbols.define(ts)) {
        error("SEMA002",
              "train declaration '" + ts.name +
                  "' conflicts with an existing declaration",
              program_.train.span);
    }
    bool sawDataset = false;
    bool sawEpochs = false;
    bool sawBatchSize = false;
    bool sawLr = false;
    std::set<std::string> seen;
    for (const Attribute& attr : program_.train.attributes) {
        validateTrainAttribute(attr, sawDataset, sawEpochs, sawBatchSize,
                               sawLr, seen);
    }
    if (!sawDataset) {
        error("SEMA018",
              "train section is missing required attribute 'dataset'",
              program_.train.span);
    }
    if (!sawEpochs) {
        error("SEMA018",
              "train section is missing required attribute 'epochs'",
              program_.train.span);
    }
    if (!sawBatchSize) {
        error("SEMA018",
              "train section is missing required attribute 'batch_size'",
              program_.train.span);
    }
    if (!sawLr) {
        error("SEMA018",
              "train section is missing required attribute 'lr'",
              program_.train.span);
    }
    result_.symbols.pushScope("train");
    checkStmtList(program_.train.statements, false);
    result_.symbols.popScope();
}

void SemanticAnalyzer::checkUnusedTensors() {
    std::set<std::string> declared;
    for (const TensorDecl& d : program_.tensors) declared.insert(d.name);
    for (const auto& kv : result_.tensors) {
        if (!declared.count(kv.first)) continue;
        if (!kv.second.used) {
            warning("SEMA101",
                    "tensor '" + kv.first +
                        "' is declared but never used by any graph or training config",
                    kv.second.span);
        }
    }
}

// ---- driver entry ---------------------------------------------------------

CheckedModule SemanticAnalyzer::run() {
    if (program_.hasVersion) {
        if (!syntaxVersionSupported(program_.version)) {
            error("SEMA001",
                  "unsupported model spec version '" + program_.version +
                      "' (expected 1.x)",
                  program_.versionSpan);
        }
    } else {
        error("SEMA001", "missing version directive", program_.span);
    }
    registerBuiltins();
    registerImports();
    registerModel();
    registerUserOps();
    checkTensors();
    checkGraphs();
    checkTrain();
    checkUnusedTensors();
    return std::move(result_);
}

CheckedModule analyze(const Program& program, const SemanticOptions& options) {
    SemanticAnalyzer analyzer(program, options);
    return analyzer.run();
}

} // namespace qwan::compiler::frontend
