// QWAN compiler frontend — semantic analysis, symbol tables, type/shape
// checking, constant evaluation, import namespaces, graph elaboration and
// schema-aware settings validation. C++17 standard library only.
#include "sema.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <limits>
#include <memory>
#include <set>
#include <sstream>
#include <utility>
#include <vector>

namespace qwan::compiler::frontend {

// ---- value / shape / type formatting --------------------------------------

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

std::string SymbolTable::dump() const {
    std::ostringstream out;
    for (std::size_t i = 0; i < scopes_.size(); ++i) {
        out << "scope " << i << " (" << scopes_[i].label << ")\n";
        for (const auto& kv : scopes_[i].symbols) {
            out << "  " << symbolKindName(kv.second.kind) << ' '
                << kv.second.name << " : " << kv.second.type.toString()
                << '\n';
        }
    }
    return out.str();
}

// ---- built-in op/function registries --------------------------------------

namespace {

TypeInfo tyInt() { return TypeInfo::primitive(TypeInfo::Kind::Int); }
TypeInfo tyFloat() { return TypeInfo::primitive(TypeInfo::Kind::Float); }
TypeInfo tyBool() { return TypeInfo::primitive(TypeInfo::Kind::Bool); }
TypeInfo tyString() { return TypeInfo::primitive(TypeInfo::Kind::String); }
TypeInfo tyTensor() { return TypeInfo::tensor(); }
TypeInfo tyShape() { return TypeInfo::shapeType(); }
TypeInfo tyIntList() {
    TypeInfo t;
    t.kind = TypeInfo::Kind::List;
    t.elements.push_back(tyInt());
    return t;
}

OpParamInfo makeParam(std::string name, TypeInfo type, bool optional = false) {
    OpParamInfo p;
    p.name = std::move(name);
    p.type = std::move(type);
    p.optional = optional;
    return p;
}

OpAttributeInfo makeAttr(std::string name, TypeInfo type, bool required,
                         bool hasDefault = false, Value def = Value::invalid(),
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

OpSignature makeOp(std::string name, int opCode, int outputCount,
                   std::vector<OpParamInfo> params, int minArgs, int maxArgs,
                   ShapeRule rule, std::vector<OpAttributeInfo> attrs = {},
                   bool variadic = false) {
    OpSignature s;
    s.name = std::move(name);
    s.opCode = opCode;
    s.outputCount = outputCount;
    s.params = std::move(params);
    s.minArgs = minArgs;
    s.maxArgs = maxArgs;
    s.variadic = variadic;
    s.attributes = std::move(attrs);
    s.returnType = tyTensor();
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

    // Codes 1-3 are generated by declarations and are not callable.
    add(makeOp("input", 1, 1, {}, 0, 0, ShapeRule::Unknown));
    add(makeOp("output", 2, 0, {}, 0, 0, ShapeRule::Unknown));
    add(makeOp("const", 3, 1, {}, 0, 0, ShapeRule::Unknown));

    {
        OpSignature s = makeOp(
            "matmul", 4, 1,
            {makeParam("a", tyTensor()), makeParam("b", tyTensor())}, 2, 2,
            ShapeRule::MatMul,
            {makeAttr("transpose_a", tyBool(), false, true,
                      Value::makeBool(false)),
             makeAttr("transpose_b", tyBool(), false, true,
                      Value::makeBool(false))});
        add(std::move(s));
    }
    {
        auto hb = makeAttr("has_bias", tyBool(), false, true,
                           Value::makeBool(true));
        add(makeOp("linear", 5, 1,
                   {makeParam("x", tyTensor()),
                    makeParam("weight", tyTensor()),
                    makeParam("bias", tyTensor(), true)},
                   2, 3, ShapeRule::Linear, {hb}));
    }
    {
        auto vocab = makeAttr("vocab_size", tyInt(), true);
        vocab.positive = true;
        auto dim = makeAttr("dim", tyInt(), true);
        dim.positive = true;
        add(makeOp("embedding", 6, 1,
                   {makeParam("indices", tyTensor()),
                    makeParam("table", tyTensor())},
                   2, 2, ShapeRule::Embedding,
                   {vocab, dim,
                    makeAttr("padding_idx", tyInt(), false, true,
                             Value::makeInt(-1))}));
    }
    {
        auto axis = makeAttr("axis", tyInt(), false, true, Value::makeInt(-1));
        auto eps = makeAttr("eps", tyFloat(), false, true,
                            Value::makeFloat(1e-5));
        eps.positive = true;
        add(makeOp("layernorm", 7, 1,
                   {makeParam("x", tyTensor()),
                    makeParam("gamma", tyTensor()),
                    makeParam("beta", tyTensor())},
                   3, 3, ShapeRule::LayerNorm, {axis, eps}));
    }
    {
        auto axis = makeAttr("axis", tyInt(), false, true, Value::makeInt(-1));
        auto eps = makeAttr("eps", tyFloat(), false, true,
                            Value::makeFloat(1e-5));
        eps.positive = true;
        add(makeOp("rmsnorm", 8, 1,
                   {makeParam("x", tyTensor()), makeParam("weight", tyTensor())},
                   2, 2, ShapeRule::RMSNorm, {axis, eps}));
    }
    add(makeOp("relu", 9, 1, {makeParam("x", tyTensor())}, 1, 1,
               ShapeRule::SameAsFirst));
    add(makeOp("gelu", 10, 1, {makeParam("x", tyTensor())}, 1, 1,
               ShapeRule::SameAsFirst,
               {makeAttr("approximate", tyString(), false, true,
                         Value::makeString("none"), {"none", "tanh"})}));
    add(makeOp("silu", 11, 1, {makeParam("x", tyTensor())}, 1, 1,
               ShapeRule::SameAsFirst));
    add(makeOp("softmax", 12, 1, {makeParam("x", tyTensor())}, 1, 1,
               ShapeRule::SameAsFirst,
               {makeAttr("axis", tyInt(), false, true, Value::makeInt(-1))}));
    {
        auto heads = makeAttr("num_heads", tyInt(), true);
        heads.positive = true;
        auto headDim = makeAttr("head_dim", tyInt(), true);
        headDim.positive = true;
        auto kv = makeAttr("num_kv_heads", tyInt(), false, true,
                           Value::makeInt(0));
        kv.nonNegative = true;
        auto scale = makeAttr("scale", tyFloat(), false, true,
                              Value::makeFloat(0.0));
        scale.nonNegative = true;
        add(makeOp("attention", 13, 1,
                   {makeParam("q", tyTensor()), makeParam("k", tyTensor()),
                    makeParam("v", tyTensor()),
                    makeParam("mask", tyTensor(), true)},
                   3, 4, ShapeRule::Attention,
                   {heads, kv, headDim, scale,
                    makeAttr("causal", tyBool(), false, true,
                             Value::makeBool(false))}));
    }
    {
        auto ign = makeAttr("ignore_index", tyInt(), false, true,
                            Value::makeInt(-1));
        auto red = makeAttr("reduction", tyString(), false, true,
                            Value::makeString("mean"),
                            {"mean", "sum", "none"});
        add(makeOp("cross_entropy", 14, 1,
                   {makeParam("logits", tyTensor()),
                    makeParam("targets", tyTensor())},
                   2, 2, ShapeRule::Loss, {ign, red}));
    }
    {
        auto red = makeAttr("reduction", tyString(), false, true,
                            Value::makeString("mean"),
                            {"mean", "sum", "none"});
        add(makeOp("mse", 15, 1,
                   {makeParam("pred", tyTensor()), makeParam("target", tyTensor())},
                   2, 2, ShapeRule::Loss, {red}));
    }
    add(makeOp("add", 16, 1,
               {makeParam("a", tyTensor()), makeParam("b", tyTensor())}, 2, 2,
               ShapeRule::Broadcast));
    add(makeOp("mul", 17, 1,
               {makeParam("a", tyTensor()), makeParam("b", tyTensor())}, 2, 2,
               ShapeRule::Broadcast));
    add(makeOp("reshape", 18, 1, {makeParam("x", tyTensor())}, 1, 1,
               ShapeRule::ReshapeAttr,
               {makeAttr("shape", tyIntList(), true)}));
    add(makeOp("transpose", 19, 1, {makeParam("x", tyTensor())}, 1, 1,
               ShapeRule::Transpose,
               {makeAttr("perm", tyIntList(), false)}));
    add(makeOp("concat", 20, 1,
               {makeParam("a", tyTensor()), makeParam("b", tyTensor())}, 2, -1,
               ShapeRule::Concat,
               {makeAttr("axis", tyInt(), true)}, true));
    add(makeOp("cast", 21, 1, {makeParam("x", tyTensor())}, 1, 1,
               ShapeRule::Cast,
               {makeAttr("dtype", tyString(), true, false, Value::invalid(),
                         {"f32", "f16", "i32", "u8"})}));
    {
        auto dtype = makeAttr("dtype", tyString(), true, false,
                              Value::invalid(), {"i8", "i4"});
        auto scheme = makeAttr("scheme", tyString(), true, false,
                               Value::invalid(),
                               {"per_tensor", "per_channel", "per_group"});
        add(makeOp("quantize", 22, 3, {makeParam("x", tyTensor())}, 1, 1,
                   ShapeRule::Quantize,
                   {dtype, scheme,
                    makeAttr("axis", tyInt(), false, true,
                             Value::makeInt(0)),
                    makeAttr("group_size", tyInt(), false, true,
                             Value::makeInt(0))}));
    }
    {
        auto dtype = makeAttr("dtype", tyString(), true, false,
                              Value::invalid(), {"i8", "i4"});
        auto scheme = makeAttr("scheme", tyString(), true, false,
                               Value::invalid(),
                               {"per_tensor", "per_channel", "per_group"});
        add(makeOp("dequantize", 23, 1,
                   {makeParam("q", tyTensor()), makeParam("scales", tyTensor()),
                    makeParam("zero_points", tyTensor())},
                   3, 3, ShapeRule::Dequantize,
                   {dtype, scheme,
                    makeAttr("axis", tyInt(), false, true,
                             Value::makeInt(0)),
                    makeAttr("group_size", tyInt(), false, true,
                             Value::makeInt(0))}));
    }
    return m;
}

// ---- general helpers ------------------------------------------------------

bool isValidUtf8(const std::string& s) {
    std::size_t i = 0;
    while (i < s.size()) {
        unsigned char c = static_cast<unsigned char>(s[i]);
        if (c < 0x80) {
            ++i;
            continue;
        }
        std::size_t n = 0;
        std::uint32_t cp = 0;
        if ((c & 0xE0) == 0xC0) {
            n = 2;
            cp = c & 0x1F;
        } else if ((c & 0xF0) == 0xE0) {
            n = 3;
            cp = c & 0x0F;
        } else if ((c & 0xF8) == 0xF0) {
            n = 4;
            cp = c & 0x07;
        } else {
            return false;
        }
        if (i + n > s.size()) return false;
        for (std::size_t k = 1; k < n; ++k) {
            unsigned char cc = static_cast<unsigned char>(s[i + k]);
            if ((cc & 0xC0) != 0x80) return false;
            cp = (cp << 6) | (cc & 0x3F);
        }
        if ((n == 2 && cp < 0x80) || (n == 3 && cp < 0x800) ||
            (n == 4 && cp < 0x10000) || cp > 0x10FFFF ||
            (cp >= 0xD800 && cp <= 0xDFFF)) {
            return false;
        }
        i += n;
    }
    return true;
}

bool containsNul(const std::string& s) {
    return s.find('\0') != std::string::npos;
}

bool looksLikeUrl(const std::string& s) {
    for (std::size_t i = 0; i < s.size(); ++i) {
        if (s[i] == ':') {
            if (i == 1 &&
                ((s[0] >= 'a' && s[0] <= 'z') ||
                 (s[0] >= 'A' && s[0] <= 'Z'))) {
                continue; // Windows drive letter; handled as absolute below.
            }
            return true;
        }
    }
    return false;
}

bool isAbsPath(const std::string& p) {
    if (p.empty()) return false;
    if (p[0] == '/' || p[0] == '\\') return true;
    return p.size() >= 2 && p[1] == ':';
}

std::string normalizePathSimple(const std::string& path) {
    if (path.empty()) return path;
    std::string p = path;
    for (char& c : p) {
        if (c == '\\') c = '/';
    }
    bool abs = !p.empty() && p[0] == '/';
    std::vector<std::string> parts;
    std::size_t i = 0;
    while (i < p.size()) {
        while (i < p.size() && p[i] == '/') ++i;
        if (i >= p.size()) break;
        std::size_t j = i;
        while (j < p.size() && p[j] != '/') ++j;
        std::string seg = p.substr(i, j - i);
        i = j;
        if (seg == ".") continue;
        if (seg == "..") {
            if (!parts.empty() && parts.back() != "..") {
                parts.pop_back();
            } else if (!abs) {
                parts.push_back("..");
            }
        } else {
            parts.push_back(seg);
        }
    }
    std::string out = abs ? "/" : "";
    for (std::size_t k = 0; k < parts.size(); ++k) {
        if (k) out += '/';
        out += parts[k];
    }
    if (out.empty()) out = abs ? "/" : ".";
    return out;
}

std::string dirOf(const std::string& path) {
    std::string p = normalizePathSimple(path);
    std::size_t pos = p.find_last_of('/');
    if (pos == std::string::npos) return {};
    if (pos == 0) return "/";
    return p.substr(0, pos);
}

std::string joinPath(const std::string& dir, const std::string& rel) {
    if (rel.empty()) return dir;
    if (isAbsPath(rel) || dir.empty()) return normalizePathSimple(rel);
    if (dir == "/") return normalizePathSimple("/" + rel);
    return normalizePathSimple(dir + "/" + rel);
}

bool readWholeFile(const std::string& path,
                   const std::function<bool(const std::string&, std::string&)>& reader,
                   std::string& out) {
    if (reader) {
        if (reader(path, out)) return true;
    }
    std::ifstream in(path, std::ios::binary);
    if (!in) return false;
    std::ostringstream os;
    os << in.rdbuf();
    if (in.bad()) return false;
    out = os.str();
    return true;
}

std::uint32_t crc32cBytes(const std::string& data) {
    static std::uint32_t table[256];
    static bool ready = false;
    if (!ready) {
        for (std::uint32_t i = 0; i < 256; ++i) {
            std::uint32_t c = i;
            for (int k = 0; k < 8; ++k) {
                c = (c & 1U) ? (0x82F63B78U ^ (c >> 1)) : (c >> 1);
            }
            table[i] = c;
        }
        ready = true;
    }
    std::uint32_t crc = 0xFFFFFFFFU;
    for (unsigned char b : data) {
        crc = table[(crc ^ b) & 0xFFU] ^ (crc >> 8);
    }
    return crc ^ 0xFFFFFFFFU;
}

bool isFloatDtype(const std::string& d) { return d == "f32" || d == "f16"; }
bool isQuantDtype(const std::string& d) { return d == "i8" || d == "i4"; }
bool isIntDtype(const std::string& d) {
    return d == "i8" || d == "i4" || d == "i32" || d == "u32" || d == "u8";
}
bool isTensorDeclDtype(const std::string& d) {
    return d == "f32" || d == "f16" || d == "i8" || d == "i4" || d == "i32";
}
bool isGraphDtype(const std::string& d) {
    return d == "f32" || d == "f16" || d == "i8" || d == "i4" || d == "i32" ||
           d == "u8";
}
bool isFloatOrQuantDtype(const std::string& d) {
    return d == "f32" || d == "f16" || d == "i8" || d == "i4";
}

std::string joinStrings(const std::vector<std::string>& items,
                        const std::string& sep) {
    std::string out;
    for (std::size_t i = 0; i < items.size(); ++i) {
        if (i) out += sep;
        out += items[i];
    }
    return out;
}

bool checkedAdd64(std::int64_t a, std::int64_t b, std::int64_t& out) {
    const std::int64_t mx = std::numeric_limits<std::int64_t>::max();
    const std::int64_t mn = std::numeric_limits<std::int64_t>::min();
    if ((b > 0 && a > mx - b) || (b < 0 && a < mn - b)) return false;
    out = a + b;
    return true;
}

bool checkedSub64(std::int64_t a, std::int64_t b, std::int64_t& out) {
    const std::int64_t mx = std::numeric_limits<std::int64_t>::max();
    const std::int64_t mn = std::numeric_limits<std::int64_t>::min();
    if ((b < 0 && a > mx + b) || (b > 0 && a < mn + b)) return false;
    out = a - b;
    return true;
}

bool checkedMul64(std::int64_t a, std::int64_t b, std::int64_t& out) {
    const std::int64_t mx = std::numeric_limits<std::int64_t>::max();
    const std::int64_t mn = std::numeric_limits<std::int64_t>::min();
    if (a == 0 || b == 0) {
        out = 0;
        return true;
    }
    if (a > 0) {
        if (b > 0) {
            if (a > mx / b) return false;
        } else {
            if (b < mn / a) return false;
        }
    } else {
        if (b > 0) {
            if (a < mn / b) return false;
        } else {
            if (a != 0 && b < mx / a) return false;
        }
    }
    out = a * b;
    return true;
}

bool checkedNeg64(std::int64_t a, std::int64_t& out) {
    if (a == std::numeric_limits<std::int64_t>::min()) return false;
    out = -a;
    return true;
}

// ---- constant evaluation --------------------------------------------------

struct EvalResult {
    Value value = Value::invalid();
    bool ok = false;
    std::string code;
    std::string message;
};

EvalResult evalFailure(const std::string& code, const std::string& msg) {
    EvalResult r;
    r.ok = false;
    r.code = code;
    r.message = msg;
    return r;
}

EvalResult evalSuccess(Value v) {
    EvalResult r;
    r.value = std::move(v);
    r.ok = true;
    return r;
}

EvalResult evalConstExpr(const ExprPtr& expr, int depth = 0) {
    if (!expr) return evalFailure("QMS0213", "empty constant expression");
    if (depth > 128) {
        return evalFailure("QMS0213", "constant expression nesting limit exceeded");
    }
    const Expr& e = *expr;
    switch (e.kind) {
        case Expr::Kind::Error:
            return evalFailure("QMS0213", "invalid expression");
        case Expr::Kind::IntLit:
            return evalSuccess(Value::makeInt(e.intValue));
        case Expr::Kind::FloatLit:
            if (!std::isfinite(e.floatValue)) {
                return evalFailure("QMS0213", "non-finite floating literal");
            }
            return evalSuccess(Value::makeFloat(e.floatValue));
        case Expr::Kind::BoolLit:
            return evalSuccess(Value::makeBool(e.boolValue));
        case Expr::Kind::StringLit:
            return evalSuccess(Value::makeString(e.stringValue));
        case Expr::Kind::NullLit:
            return evalSuccess(Value::makeNull());
        case Expr::Kind::Wildcard:
            return evalFailure("QMS0213", "'?' is not a constant value");
        case Expr::Kind::Ident:
            if (e.name == "true") return evalSuccess(Value::makeBool(true));
            if (e.name == "false") return evalSuccess(Value::makeBool(false));
            if (e.name == "null") return evalSuccess(Value::makeNull());
            return evalFailure("QMS0213",
                               "non-constant identifier '" + e.name +
                                   "' in constant expression");
        case Expr::Kind::Member:
            return evalFailure("QMS0213",
                               "qualified name is not a constant value");
        case Expr::Kind::List: {
            std::vector<Value> items;
            for (const ExprPtr& item : e.elements) {
                EvalResult r = evalConstExpr(item, depth + 1);
                if (!r.ok) return r;
                items.push_back(std::move(r.value));
            }
            return evalSuccess(Value::makeList(std::move(items)));
        }
        case Expr::Kind::Shape:
        case Expr::Kind::Tuple:
            return evalFailure("QMS0213", "unsupported constant expression form");
        case Expr::Kind::Index:
        case Expr::Kind::Call:
            return evalFailure("QMS0213",
                               "calls and indexing are not constant expressions");
        case Expr::Kind::Unary: {
            EvalResult r = evalConstExpr(e.lhs, depth + 1);
            if (!r.ok) return r;
            const Value& v = r.value;
            if (e.unaryOp == UnaryOp::Not) {
                if (v.kind != Value::Kind::Bool) {
                    return evalFailure("QMS0213",
                                       "'!' requires a bool operand");
                }
                return evalSuccess(Value::makeBool(!v.boolValue));
            }
            if (e.unaryOp == UnaryOp::Pos) {
                if (v.kind != Value::Kind::Int && v.kind != Value::Kind::Float) {
                    return evalFailure("QMS0213",
                                       "unary '+' requires a numeric operand");
                }
                return r;
            }
            if (v.kind == Value::Kind::Int) {
                std::int64_t out = 0;
                if (!checkedNeg64(v.intValue, out)) {
                    return evalFailure("QMS0213",
                                       "integer overflow in unary '-'");
                }
                return evalSuccess(Value::makeInt(out));
            }
            if (v.kind == Value::Kind::Float) {
                return evalSuccess(Value::makeFloat(-v.floatValue));
            }
            return evalFailure("QMS0213", "unary '-' requires a numeric operand");
        }
        case Expr::Kind::Conditional: {
            EvalResult c = evalConstExpr(e.lhs, depth + 1);
            if (!c.ok) return c;
            if (c.value.kind != Value::Kind::Bool) {
                return evalFailure("QMS0213",
                                   "conditional expression requires bool condition");
            }
            EvalResult t = evalConstExpr(e.rhs, depth + 1);
            if (!t.ok) return t;
            EvalResult f = evalConstExpr(e.third, depth + 1);
            if (!f.ok) return f;
            if (t.value.kind != f.value.kind) {
                return evalFailure("QMS0213",
                                   "conditional branches have different types");
            }
            return c.value.boolValue ? t : f;
        }
        case Expr::Kind::Binary: {
            EvalResult l = evalConstExpr(e.lhs, depth + 1);
            if (!l.ok) return l;
            EvalResult r = evalConstExpr(e.rhs, depth + 1);
            if (!r.ok) return r;
            const Value& a = l.value;
            const Value& b = r.value;
            bool bothInt = a.kind == Value::Kind::Int &&
                           b.kind == Value::Kind::Int;
            bool bothFloat = a.kind == Value::Kind::Float &&
                             b.kind == Value::Kind::Float;
            bool bothBool = a.kind == Value::Kind::Bool &&
                            b.kind == Value::Kind::Bool;
            switch (e.binaryOp) {
                case BinaryOp::And:
                case BinaryOp::Or:
                    if (!bothBool) {
                        return evalFailure("QMS0213",
                                           "logical operator requires bool operands");
                    }
                    return evalSuccess(Value::makeBool(
                        e.binaryOp == BinaryOp::And ? (a.boolValue && b.boolValue)
                                                    : (a.boolValue || b.boolValue)));
                case BinaryOp::Add:
                case BinaryOp::Sub:
                case BinaryOp::Mul:
                case BinaryOp::Div:
                case BinaryOp::Mod: {
                    if (!bothInt && !bothFloat) {
                        return evalFailure(
                            "QMS0213",
                            "arithmetic operands must have the same numeric type");
                    }
                    if (e.binaryOp == BinaryOp::Mod && !bothInt) {
                        return evalFailure("QMS0213",
                                           "'%' requires integer operands");
                    }
                    if (bothInt) {
                        std::int64_t out = 0;
                        if (e.binaryOp == BinaryOp::Add) {
                            if (!checkedAdd64(a.intValue, b.intValue, out)) {
                                return evalFailure("QMS0213",
                                                   "integer overflow in '+'");
                            }
                        } else if (e.binaryOp == BinaryOp::Sub) {
                            if (!checkedSub64(a.intValue, b.intValue, out)) {
                                return evalFailure("QMS0213",
                                                   "integer overflow in '-'");
                            }
                        } else if (e.binaryOp == BinaryOp::Mul) {
                            if (!checkedMul64(a.intValue, b.intValue, out)) {
                                return evalFailure("QMS0213",
                                                   "integer overflow in '*'");
                            }
                        } else {
                            if (b.intValue == 0) {
                                return evalFailure("QMS0213",
                                                   "integer division by zero");
                            }
                            if (a.intValue ==
                                    std::numeric_limits<std::int64_t>::min() &&
                                b.intValue == -1) {
                                return evalFailure("QMS0213",
                                                   "integer division overflow");
                            }
                            out = (e.binaryOp == BinaryOp::Div)
                                      ? a.intValue / b.intValue
                                      : a.intValue % b.intValue;
                        }
                        return evalSuccess(Value::makeInt(out));
                    }
                    double out = 0.0;
                    if (e.binaryOp == BinaryOp::Add) out = a.floatValue + b.floatValue;
                    else if (e.binaryOp == BinaryOp::Sub) out = a.floatValue - b.floatValue;
                    else if (e.binaryOp == BinaryOp::Mul) out = a.floatValue * b.floatValue;
                    else {
                        if (b.floatValue == 0.0) {
                            return evalFailure("QMS0213",
                                               "floating division by zero");
                        }
                        out = a.floatValue / b.floatValue;
                    }
                    if (!std::isfinite(out)) {
                        return evalFailure("QMS0213",
                                           "non-finite floating result");
                    }
                    return evalSuccess(Value::makeFloat(out));
                }
                case BinaryOp::Eq:
                case BinaryOp::NotEq: {
                    bool eq = false;
                    if (bothInt) eq = a.intValue == b.intValue;
                    else if (bothFloat) eq = a.floatValue == b.floatValue;
                    else if (bothBool) eq = a.boolValue == b.boolValue;
                    else if (a.kind == Value::Kind::Null &&
                             b.kind == Value::Kind::Null) eq = true;
                    else {
                        return evalFailure(
                            "QMS0213",
                            "equality operands must have the same scalar type");
                    }
                    return evalSuccess(Value::makeBool(
                        e.binaryOp == BinaryOp::Eq ? eq : !eq));
                }
                case BinaryOp::Less:
                case BinaryOp::LessEq:
                case BinaryOp::Greater:
                case BinaryOp::GreaterEq: {
                    if (!bothInt && !bothFloat) {
                        return evalFailure(
                            "QMS0213",
                            "relational operands must have the same numeric type");
                    }
                    bool res = false;
                    if (bothInt) {
                        if (e.binaryOp == BinaryOp::Less) res = a.intValue < b.intValue;
                        else if (e.binaryOp == BinaryOp::LessEq) res = a.intValue <= b.intValue;
                        else if (e.binaryOp == BinaryOp::Greater) res = a.intValue > b.intValue;
                        else res = a.intValue >= b.intValue;
                    } else {
                        if (e.binaryOp == BinaryOp::Less) res = a.floatValue < b.floatValue;
                        else if (e.binaryOp == BinaryOp::LessEq) res = a.floatValue <= b.floatValue;
                        else if (e.binaryOp == BinaryOp::Greater) res = a.floatValue > b.floatValue;
                        else res = a.floatValue >= b.floatValue;
                    }
                    return evalSuccess(Value::makeBool(res));
                }
            }
            break;
        }
    }
    return evalFailure("QMS0213", "unsupported constant expression");
}

bool valueToJson(const Value& v, JsonValue& out) {
    switch (v.kind) {
        case Value::Kind::Invalid:
            return false;
        case Value::Kind::Int:
            out = JsonValue::makeInt(v.intValue);
            return true;
        case Value::Kind::Float:
            out = JsonValue::makeNumber(v.floatValue);
            return true;
        case Value::Kind::Bool:
            out = JsonValue::makeBool(v.boolValue);
            return true;
        case Value::Kind::String:
            out = JsonValue::makeString(v.stringValue);
            return true;
        case Value::Kind::Null:
            out = JsonValue::null();
            return true;
        case Value::Kind::List: {
            std::vector<JsonValue> items;
            for (const Value& item : v.list) {
                JsonValue j;
                if (!valueToJson(item, j)) return false;
                items.push_back(std::move(j));
            }
            out = JsonValue::makeArray(std::move(items));
            return true;
        }
        default:
            return false;
    }
}

JsonValue metaValueToJson(const Value& v) {
    JsonValue j;
    if (valueToJson(v, j)) return j;
    return JsonValue::makeString(v.toString());
}

// ---- module environments --------------------------------------------------

struct ModuleEnv {
    const Program* program = nullptr;
    const ImportedModule* node = nullptr;
    std::string path;
    std::map<std::string, ModuleEnv*> aliases;
    std::map<std::string, const TensorDecl*> localTensors;
    std::map<std::string, const OpDecl*> localOps;
    std::map<std::string, const ModelDecl*> localModels;
    std::map<std::string, const TensorDecl*> importedTensors;
    std::map<std::string, const OpDecl*> importedOps;
    std::map<std::string, std::string> tensorOrigins;
    // Exported namespace: own declarations plus unaliased imports.
    std::map<std::string, const TensorDecl*> exportTensors;
    std::map<std::string, const OpDecl*> exportOps;
    std::map<std::string, const ModelDecl*> exportModels;
    int state = 0; // 0 = unvisited, 1 = building, 2 = done
};

} // namespace

// ---- builtin registry public accessors ------------------------------------

const std::map<std::string, OpSignature>& builtinOpRegistry() {
    static const std::map<std::string, OpSignature> registry = buildBuiltinOps();
    return registry;
}

const std::map<std::string, TypeInfo>& builtinFunctionRegistry() {
    static const std::map<std::string, TypeInfo> registry = []() {
        std::map<std::string, TypeInfo> m;
        TypeInfo fn = TypeInfo::named(TypeInfo::Kind::Function, "builtin");
        const char* names[] = {"len", "range", "min", "max", "abs", "sqrt",
                               "exp", "log", "pow", "clamp", "int", "float",
                               "bool", "str", "floor", "ceil", "round",
                               "shape", "size"};
        for (const char* n : names) m.emplace(n, fn);
        return m;
    }();
    return registry;
}

// ---- semantic analyzer ----------------------------------------------------

namespace {

bool isCallableBuiltin(const OpSignature& sig) {
    return sig.builtin && sig.opCode >= 4 && sig.opCode <= 23;
}

struct DimBindings {
    std::map<std::string, std::int64_t> values;

    Dim resolve(const Dim& d) const {
        if (d.kind == Dim::Kind::Symbol) {
            auto it = values.find(d.symbol);
            if (it != values.end()) return Dim::literal(it->second);
        }
        return d;
    }

    bool unify(const Dim& a, const Dim& b, Dim& out) {
        Dim ra = resolve(a);
        Dim rb = resolve(b);
        if (ra.kind == Dim::Kind::Unknown || rb.kind == Dim::Kind::Unknown) {
            out = (ra.kind == Dim::Kind::Unknown) ? rb : ra;
            return true;
        }
        if (ra.kind == Dim::Kind::Literal && rb.kind == Dim::Kind::Literal) {
            if (ra.value == 0) {
                out = rb;
                return true;
            }
            if (rb.value == 0) {
                out = ra;
                return true;
            }
            if (ra.value != rb.value) return false;
            out = ra;
            return true;
        }
        if (ra.kind == Dim::Kind::Literal && rb.kind == Dim::Kind::Symbol) {
            if (ra.value == 0) {
                out = rb;
                return true;
            }
            values[rb.symbol] = ra.value;
            out = ra;
            return true;
        }
        if (ra.kind == Dim::Kind::Symbol && rb.kind == Dim::Kind::Literal) {
            if (rb.value == 0) {
                out = ra;
                return true;
            }
            values[ra.symbol] = rb.value;
            out = rb;
            return true;
        }
        if (ra.kind == Dim::Kind::Symbol && rb.kind == Dim::Kind::Symbol) {
            if (ra.symbol == rb.symbol) {
                out = ra;
                return true;
            }
            out = ra;
            return true;
        }
        out = ra;
        return true;
    }

    bool unifyShape(const ShapeInfo& expected, const ShapeInfo& actual,
                    ShapeInfo& out) {
        if (!expected.known || expected.isScalar) {
            out = actual;
            return true;
        }
        if (!actual.known) {
            out = expected;
            return true;
        }
        if (actual.isScalar) {
            out = expected;
            return true;
        }
        if (expected.dims.size() != actual.dims.size()) return false;
        ShapeInfo r;
        r.known = true;
        for (std::size_t i = 0; i < expected.dims.size(); ++i) {
            Dim d;
            if (!unify(expected.dims[i], actual.dims[i], d)) return false;
            r.dims.push_back(d);
        }
        out = r;
        return true;
    }

    ShapeInfo resolveShape(const ShapeInfo& s) const {
        ShapeInfo out = s;
        for (Dim& d : out.dims) {
            d = resolve(d);
        }
        return out;
    }
};

struct TensorCheckState {
    bool quantized = false;
    bool quantValid = true;
    std::string scheme;
    std::int64_t quantCount = 0;
};

struct GraphDeps {
    std::map<std::string, std::vector<std::string>> edges;
    std::map<std::string, Span> spans;
};

class Analyzer {
public:
    Analyzer(const Program& program, const SemanticOptions& options)
        : program_(program), options_(options) {
        file_ = options_.sourcePath.empty() ? "<input>" : options_.sourcePath;
        result_.diagnostics.setDefaultFile(file_);
        result_.version = program.version;
        result_.sourcePath = options_.sourcePath;
        result_.hasModel = false;
        result_.hasMeta = false;
        result_.hasTokenizer = false;
        result_.hasTrain = false;
    }

    CheckedModule run();

private:
    // Diagnostics.
    void error(const std::string& code, const std::string& message,
               const Span& span, const std::string& hint = {}) {
        result_.diagnostics.error(code, message, span, file_, hint);
    }
    void warning(const std::string& code, const std::string& message,
                 const Span& span, const std::string& hint = {}) {
        result_.diagnostics.warning(code, message, span, file_, hint);
    }

    // Settings/schema.
    void loadSettingsConfig();
    void populateSchemaDefaults();
    void processConfigBlock(const ConfigBlock& block, ConfigBlockKind inherited,
                            std::vector<std::string>& groups, bool record,
                            std::map<std::string, JsonValue>* rawConfigs,
                            std::map<std::string, JsonValue>* settingsOut);

    // Module/import environment.
    ModuleEnv* ensureEnv(const Program* program, const std::string& path,
                         const ImportedModule* node,
                         std::vector<const Program*>& stack);
    void collectUnitEnvs();
    void buildModelMap();
    const ModelDecl* selectModel();
    std::string unitPath(const ModuleEnv* env) const {
        return env && !env->path.empty() ? env->path : file_;
    }

    // Model metadata/config.
    void validateMeta(const ModelDecl& model, bool record);
    void validateTokenizer(const ModelDecl& model, bool record);

    // Types and shapes.
    bool evalTypeExpr(const TypeExpr& type, const std::string& mode,
                      TypeInfo& out, bool report);
    bool evalDimExpr(const ExprPtr& expr, const std::string& mode,
                     Dim& out, bool report, int freshCounter);
    Dim makeFreshSymbol();

    // Tensors.
    const TypeInfo& tensorSignature(const TensorDecl& decl, ModuleEnv* env);
    void validateTensors(const ModelDecl& model, ModuleEnv* env, bool record);
    void validateTensor(const TensorDecl& decl, bool record);
    void validateQuantClause(const TensorDecl& decl, const ShapeInfo& shape,
                             const std::string& dtype, TensorCheckState& st);
    bool validateQuantData(const QuantData& data, const TensorDecl& decl,
                           bool isScales, std::int64_t count,
                           const std::string& dtype);
    bool validateFileInit(const std::vector<CallArg>& args,
                          const std::string& context, std::uint64_t requiredBytes,
                          const std::string& expectedFormat,
                          const std::string& dtypeForFormat,
                          std::string* outBytes, bool report);
    bool resolveDataPath(const std::string& spec, const Span& span,
                         std::string& resolved, bool report);
    bool validateConstLiteral(const Value& v, const std::string& dtype,
                              const std::string& context, const Span& span,
                              bool report);
    bool validateInlineElement(const Value& v, const std::string& dtype,
                               const std::string& context, const Span& span,
                               bool report);
    std::uint64_t dataSizeFor(const std::string& dtype,
                              std::uint64_t elements) const;

    // Ops.
    struct Scope {
        const ModelDecl* model = nullptr;
        ModuleEnv* env = nullptr;
        bool graphContext = false;
        bool opBody = false;
        std::map<std::string, TypeInfo> values; // op locals/params or graph values
        std::map<std::string, const TensorDecl*> localTensors;
        std::map<std::string, const OpDecl*> localOps;
        std::map<std::string, std::set<std::string>>* deps = nullptr;
        std::string nodeName;
        std::set<std::string>* futureNodes = nullptr;
        std::map<std::string, std::string>* producers = nullptr;
        std::set<std::string> tensorUses;
        std::set<std::string> trainableTensors;
    };

    struct CallInfo {
        bool valid = false;
        bool composite = false;
        bool builtin = false;
        std::string name;
        const OpDecl* compositeDecl = nullptr;
        std::vector<TypeInfo> outputs;
        std::map<std::string, Value> attrs;
    };

    const TensorDecl* resolveTensorName(const Expr& expr, Scope& scope,
                                        bool report);
    const TensorDecl* findTensorByIdent(const std::string& name, Scope& scope);
    const OpDecl* findCompositeOp(const Expr& callee, Scope& scope,
                                  bool report);
    std::string calleeName(const Expr& callee, bool& qualified,
                           std::string& alias) const;

    TypeInfo inferExprType(const ExprPtr& expr, Scope& scope, bool report);
    CallInfo checkCallExpr(const Expr& expr, Scope& scope, bool report);
    bool validateAttributes(const OpSignature& sig,
                            const std::vector<Attribute>& attrs,
                            const std::string& opName,
                            std::map<std::string, Value>& out,
                            bool report);
    bool validateAttrValue(const OpAttributeInfo& attr, const Value& v,
                           const std::string& opName, const Span& span,
                           bool report);
    bool inferBuiltin(const OpSignature& sig, const Expr& callExpr,
                      const std::vector<TypeInfo>& args,
                      const std::vector<Span>& argSpans,
                      std::map<std::string, Value>& attrs, Scope& scope,
                      std::vector<TypeInfo>& outputs, bool report);
    bool requireTensorArg(const std::string& op, std::size_t idx,
                          const std::string& pname, const TypeInfo& t,
                          const Span& span, bool report);
    bool requireFloatOrQuant(const std::string& op, const std::string& pname,
                             const TypeInfo& t, const Span& span,
                             bool report);
    bool normalizeAxis(std::int64_t axis, int rank, int& out,
                       const std::string& op, const Span& span, bool report);

    // Composite ops.
    void validateTopLevelOps(ModuleEnv* env);
    void validateModelOps(const ModelDecl& model, ModuleEnv* env, bool record);
    void validateOp(const OpDecl& op, bool record);
    void checkOpRecursion(const ModelDecl& model, ModuleEnv* env);
    void checkOpRecursionList(const std::vector<OpDecl>& ops,
                              std::map<std::string, const OpDecl*>& all,
                              ModuleEnv* env, bool topLevel);
    bool bodyCallsName(const OpDecl& op, const std::string& name) const;

    // Graphs.
    void validateGraph(const GraphDecl& graph, const ModelDecl& model,
                       ModuleEnv* env, bool record, Scope& modelScope);
    bool checkGraphNodeCall(const Expr& expr, Scope& scope, bool record,
                            CallInfo& info, std::vector<Span>& argSpans);
    void detectGraphCycles(const GraphDeps& deps, ModuleEnv* env);

    // Train.
    void validateTrain(const ModelDecl& model, const Scope& modelScope,
                       bool record);

    // Model.
    void validateModel(const ModelDecl& model, ModuleEnv* env, bool record);

    // Graph graph values for train.
    std::map<std::string, TypeInfo> trainValues_;

    const Program& program_;
    SemanticOptions options_;
    CheckedModule result_;
    std::string file_;
    SettingsResolver resolver_;
    bool settingsLoaded_ = false;
    std::map<std::string, JsonValue> resolvedSettingsDefaults_;

    std::map<const Program*, std::unique_ptr<ModuleEnv>> envPool_;
    std::vector<ModuleEnv*> unitEnvs_;
    ModuleEnv* rootEnv_ = nullptr;
    std::map<const ModelDecl*, ModuleEnv*> modelEnv_;
    std::map<std::string, const ModelDecl*> modelsByName_;
    std::vector<const ModelDecl*> allModels_;
    const ModelDecl* selectedModel_ = nullptr;
    ModuleEnv* selectedEnv_ = nullptr;

    std::map<const TensorDecl*, TypeInfo> tensorSigCache_;
    std::map<const TensorDecl*, TypeInfo> tensorTypes_;
    std::set<const TensorDecl*> quantBad_;
    std::map<const TensorDecl*, TensorCheckState> tensorStates_;
    int freshCounter_ = 0;
    std::set<std::string> builtinNames_;
    std::string activeOpName_;
    bool recordActive_ = false;
    ModuleEnv* opEnv_ = nullptr;
    const ModelDecl* opModel_ = nullptr;
};

// ---- settings/schema integration ------------------------------------------

void Analyzer::loadSettingsConfig() {
    std::string schemaErr;
    bool explicitSchema = !options_.schemaPath.empty();
    std::string schemaPath = options_.schemaPath;
    if (schemaPath.empty() && options_.loadSettings) {
        schemaPath = discoverSettingsFile(options_.sourcePath,
                                          "schema/qwan.schema.json");
        if (schemaPath.empty() && options_.sourcePath.empty()) {
            schemaPath = "schema/qwan.schema.json";
        }
    }
    if (!schemaPath.empty()) {
        std::string err;
        if (result_.settingsSchema.loadFromFile(schemaPath, err,
                                                options_.fileReader)) {
            result_.settingsSchemaLoaded = true;
            resolver_.setSchema(&result_.settingsSchema);
        } else if (explicitSchema || options_.requireSettingsSchema) {
            error(diag::trainError(),
                  "failed to load settings schema: " + err, Span{});
        }
    } else if (options_.requireSettingsSchema) {
        error(diag::trainError(),
              "settings schema not found and --require-settings-schema is set",
              Span{});
    }

    if (options_.loadSettings) {
        std::string settingsPath = options_.settingsPath;
        bool explicitSettings = !settingsPath.empty();
        if (settingsPath.empty()) {
            settingsPath = discoverSettingsFile(options_.sourcePath, "qwan.json");
        }
        if (!settingsPath.empty()) {
            std::string err;
            if (result_.settingsStore.loadFromFile(settingsPath, err,
                                                   options_.fileReader)) {
                result_.settingsFileLoaded = true;
                resolver_.setStore(&result_.settingsStore);
            } else if (explicitSettings) {
                error(diag::trainError(),
                      "failed to load project settings: " + err, Span{});
            } else {
                warning(diag::settingsWarning(),
                        "ignoring unreadable project settings: " + err,
                        Span{});
            }
        }
    }

    populateSchemaDefaults();
}

void Analyzer::populateSchemaDefaults() {
    if (!result_.settingsSchemaLoaded) return;
    SettingsResolver r(&result_.settingsSchema,
                       result_.settingsStore.loaded() ? &result_.settingsStore
                                                      : nullptr);
    for (const auto& kv : result_.settingsSchema.knobs()) {
        JsonValue v = r.effectiveValue(kv.second);
        resolvedSettingsDefaults_[kv.first] = v;
        if (selectedModel_ == nullptr) {
            // Populate defaults globally; selected config blocks override later.
            result_.settings[kv.first] = v;
        }
    }
    // If defaults already populated, ensure all keys remain available after
    // model-specific overrides.
    if (!result_.settings.empty() || result_.settingsSchemaLoaded) {
        for (const auto& kv : resolvedSettingsDefaults_) {
            if (result_.settings.find(kv.first) == result_.settings.end()) {
                result_.settings[kv.first] = kv.second;
            }
        }
    }
}

void Analyzer::processConfigBlock(const ConfigBlock& block,
                                  ConfigBlockKind inherited,
                                  std::vector<std::string>& groups, bool record,
                                  std::map<std::string, JsonValue>* rawConfigs,
                                  std::map<std::string, JsonValue>* settingsOut) {
    ConfigBlockKind kind = block.kind == ConfigBlockKind::Other ? inherited
                                                               : block.kind;
    JsonValue raw = JsonValue::makeObject();
    std::set<std::string> seenKeys;
    for (const ConfigEntry& entry : block.entries) {
        if (!seenKeys.insert(entry.key).second) {
            error(diag::duplicate(),
                  "duplicate setting '" + entry.key + "' in '" +
                      block.keyword + "' block",
                  entry.span);
            continue;
        }
        Value val;
        if (!entry.value ||
            entry.value->kind == Expr::Kind::Error) {
            continue;
        }
        EvalResult er = evalConstExpr(entry.value);
        if (!er.ok) {
            error(er.code.empty() ? diag::constEval() : er.code,
                  "setting '" + entry.key + "': " + er.message,
                  entry.span);
            continue;
        }
        val = std::move(er.value);
        JsonValue jv;
        if (!valueToJson(val, jv)) {
            error(diag::invalidValue(),
                  "setting '" + entry.key + "' has an unsupported value",
                  entry.span);
            continue;
        }
        raw.object[entry.key] = jv;

        if (!result_.settingsSchemaLoaded) {
            if (settingsOut) (*settingsOut)[entry.key] = jv;
            continue;
        }
        const SchemaKnob* knob =
            resolver_.resolveKey(kind, groups, entry.key);
        if (!knob) {
            error(diag::unknownAttr(),
                  "unknown setting '" + entry.key + "' in '" +
                      block.keyword + "' block",
                  entry.span);
            continue;
        }
        std::string verr;
        if (!resolver_.validateValue(*knob, jv, verr)) {
            error(diag::invalidValue(),
                  "invalid value for setting '" + entry.key + "': " + verr,
                  entry.span);
            continue;
        }
        if (settingsOut) (*settingsOut)[knob->path] = jv;
    }

    for (const ConfigBlock& child : block.blocks) {
        JsonValue childJson = JsonValue::makeObject();
        std::vector<std::string> childGroups = groups;
        std::string gname = child.name.empty() ? child.keyword : child.name;
        if (!gname.empty()) childGroups.push_back(gname);
        std::map<std::string, JsonValue> localRaw;
        std::map<std::string, JsonValue> localSettings;
        processConfigBlock(child, kind, childGroups, record,
                           settingsOut ? &localRaw : &localRaw,
                           settingsOut ? &localSettings : nullptr);
        for (const auto& kv : localRaw) childJson.object[kv.first] = kv.second;
        raw.object[gname] = std::move(childJson);
        if (settingsOut) {
            for (const auto& kv : localSettings) {
                (*settingsOut)[kv.first] = kv.second;
            }
        }
    }

    if (record && rawConfigs) {
        std::string key = block.name.empty() ? block.keyword
                                             : block.keyword + "." + block.name;
        if (rawConfigs->find(key) != rawConfigs->end()) {
            int suffix = 2;
            std::string base = key;
            while (rawConfigs->find(base + "#" + std::to_string(suffix)) !=
                   rawConfigs->end()) {
                ++suffix;
            }
            key = base + "#" + std::to_string(suffix);
        }
        (*rawConfigs)[key] = std::move(raw);
    }
}

// ---- module/import namespaces ---------------------------------------------

ModuleEnv* Analyzer::ensureEnv(const Program* program, const std::string& path,
                               const ImportedModule* node,
                               std::vector<const Program*>& stack) {
    if (!program) return nullptr;
    auto it = envPool_.find(program);
    if (it != envPool_.end()) {
        ModuleEnv* env = it->second.get();
        if (env->state == 1) {
            return env; // cycle; driver normally reported it
        }
        return env;
    }
    auto owned = std::make_unique<ModuleEnv>();
    ModuleEnv* env = owned.get();
    env->program = program;
    env->node = node;
    env->path = path;
    env->state = 1;
    envPool_[program] = std::move(owned);
    unitEnvs_.push_back(env);

    // Local exports from models and top-level ops.
    for (const OpDecl& op : program->ops) {
        if (!env->localOps.emplace(op.name, &op).second) {
            file_ = env->path;
            error(diag::duplicate(),
                  "duplicate top-level op '" + op.name + "'", op.span);
        }
    }
    for (const ModelDecl& model : program->models) {
        env->localModels[model.name] = &model;
        modelEnv_[&model] = env;
        for (const TensorDecl& t : model.tensors) {
            if (env->localTensors.find(t.name) == env->localTensors.end()) {
                env->localTensors[t.name] = &t;
            }
        }
        for (const OpDecl& op : model.ops) {
            if (env->localOps.find(op.name) == env->localOps.end()) {
                env->localOps[op.name] = &op;
            }
        }
    }

    // Direct imports.
    const std::vector<ImportedModule> emptyImports;
    const std::vector<ImportedModule>& children =
        node ? node->imports : options_.imports;
    (void)emptyImports;
    stack.push_back(program);
    for (const ImportedModule& child : children) {
        if (!child.program) continue;
        ModuleEnv* childEnv = ensureEnv(child.program, child.path, &child,
                                        stack);
        if (!childEnv) continue;
        if (!child.alias.empty()) {
            if (env->aliases.find(child.alias) != env->aliases.end()) {
                file_ = env->path;
                error(diag::duplicate(),
                      "duplicate import alias '" + child.alias + "'",
                      child.span);
                continue;
            }
            if (env->localTensors.count(child.alias) ||
                env->localOps.count(child.alias) ||
                env->localModels.count(child.alias)) {
                file_ = env->path;
                error(diag::duplicate(),
                      "import alias '" + child.alias +
                          "' collides with a local declaration",
                      child.span);
            }
            env->aliases[child.alias] = childEnv;
        } else {
            for (const auto& kv : childEnv->exportTensors) {
                if (env->localTensors.count(kv.first) ||
                    env->importedTensors.count(kv.first)) {
                    file_ = env->path;
                    error(diag::duplicate(),
                          "imported tensor '" + kv.first +
                              "' collides with an existing declaration",
                          child.span);
                    continue;
                }
                env->importedTensors[kv.first] = kv.second;
            }
            for (const auto& kv : childEnv->exportOps) {
                if (env->localOps.count(kv.first) ||
                    env->importedOps.count(kv.first)) {
                    file_ = env->path;
                    error(diag::duplicate(),
                          "imported op '" + kv.first +
                              "' collides with an existing declaration",
                          child.span);
                    continue;
                }
                env->importedOps[kv.first] = kv.second;
            }
        }
    }
    stack.pop_back();

    env->exportTensors = env->localTensors;
    for (const auto& kv : env->importedTensors) {
        env->exportTensors.emplace(kv.first, kv.second);
    }
    env->exportOps = env->localOps;
    for (const auto& kv : env->importedOps) {
        env->exportOps.emplace(kv.first, kv.second);
    }
    env->exportModels = env->localModels;
    for (const auto& kv : env->aliases) {
        for (const auto& mk : kv.second->exportModels) {
            env->exportModels.emplace(mk.first, mk.second);
        }
    }
    env->state = 2;
    return env;
}

void Analyzer::collectUnitEnvs() {
    std::vector<const Program*> stack;
    rootEnv_ = ensureEnv(&program_, options_.sourcePath.empty()
                                      ? std::string("<input>")
                                      : options_.sourcePath,
                         nullptr, stack);
}

void Analyzer::buildModelMap() {
    std::set<std::string> seen;
    for (ModuleEnv* env : unitEnvs_) {
        for (const ModelDecl& model : env->program->models) {
            allModels_.push_back(&model);
            modelEnv_[&model] = env;
            std::string previousFile = file_;
            file_ = env->path;
            if (!seen.insert(model.name).second) {
                error(diag::duplicate(),
                      "duplicate model name '" + model.name + "'", model.span);
            }
            modelsByName_[model.name] = &model;
            result_.modelNames.push_back(model.name);
            file_ = previousFile;
        }
    }
}

const ModelDecl* Analyzer::selectModel() {
    if (allModels_.empty()) {
        if (options_.requireModel) {
            file_ = options_.sourcePath.empty() ? "<input>" : options_.sourcePath;
            error(diag::trainError(), "no model declaration found", Span{});
        }
        return nullptr;
    }
    if (!options_.modelName.empty()) {
        const std::string& want = options_.modelName;
        std::size_t dot = want.find('.');
        if (dot != std::string::npos) {
            std::string alias = want.substr(0, dot);
            std::string name = want.substr(dot + 1);
            if (rootEnv_) {
                auto ait = rootEnv_->aliases.find(alias);
                if (ait != rootEnv_->aliases.end()) {
                    ModuleEnv* target = ait->second;
                    auto mit = target->exportModels.find(name);
                    if (mit != target->exportModels.end()) {
                        return mit->second;
                    }
                }
            }
            file_ = options_.sourcePath.empty() ? "<input>" : options_.sourcePath;
            error(diag::trainError(),
                  "model '" + want + "' not found in imported namespaces",
                  Span{});
            return nullptr;
        }
        auto it = modelsByName_.find(want);
        if (it == modelsByName_.end()) {
            file_ = options_.sourcePath.empty() ? "<input>" : options_.sourcePath;
            error(diag::trainError(), "model '" + want + "' not found",
                  Span{});
            return nullptr;
        }
        // Check for duplicate names; modelsByName_ points at the last one.
        int matches = 0;
        for (const ModelDecl* m : allModels_) {
            if (m->name == want) ++matches;
        }
        if (matches > 1) {
            file_ = options_.sourcePath.empty() ? "<input>" : options_.sourcePath;
            error(diag::trainError(),
                  "model name '" + want + "' is ambiguous across imported files",
                  Span{});
        }
        return it->second;
    }
    if (allModels_.size() == 1) return allModels_.front();
    file_ = options_.sourcePath.empty() ? "<input>" : options_.sourcePath;
    error(diag::trainError(),
          "multiple models are available (" + std::to_string(allModels_.size()) +
              "); specify --model NAME to select one",
          Span{});
    return nullptr;
}

// ---- types and shapes -----------------------------------------------------

Dim Analyzer::makeFreshSymbol() {
    ++freshCounter_;
    return Dim::symbol("?" + std::to_string(freshCounter_));
}

bool Analyzer::evalDimExpr(const ExprPtr& expr, const std::string& mode,
                           Dim& out, bool report, int freshCounter) {
    (void)freshCounter;
    if (!expr) {
        if (report) error(diag::invalidShape(), "missing dimension expression",
                          Span{});
        return false;
    }
    if (expr->kind == Expr::Kind::Wildcard) {
        if (mode == "tensor") {
            if (report) {
                error(diag::invalidShape(),
                      "'?' is not allowed in a tensor declaration dimension",
                      expr->span);
            }
            return false;
        }
        out = makeFreshSymbol();
        return true;
    }
    if (expr->kind == Expr::Kind::Ident &&
        (mode == "op" || mode == "graphInput")) {
        // Dimension identifiers are symbolic variables in op/graph types.
        out = Dim::symbol(expr->name);
        return true;
    }
    EvalResult r = evalConstExpr(expr);
    if (!r.ok) {
        if (report) {
            error(mode == "op" || mode == "graphInput" ? diag::invalidShape()
                                                       : diag::invalidShape(),
                  "dimension expression is not a constant integer: " +
                      r.message,
                  expr->span);
        }
        return false;
    }
    std::int64_t iv = 0;
    if (r.value.kind == Value::Kind::Int) {
        iv = r.value.intValue;
    } else {
        if (report) {
            error(diag::invalidShape(),
                  "dimension expression must evaluate to an integer",
                  expr->span);
        }
        return false;
    }
    if (mode == "graphInput") {
        if (iv == 0) {
            out = Dim::literal(0);
            return true;
        }
        if (iv < 0) {
            if (report) {
                error(diag::invalidShape(),
                      "graph input dimension must be >= 0, found " + r.value.toString(),
                      expr->span);
            }
            return false;
        }
        out = Dim::literal(iv);
        return true;
    }
    if (mode == "op") {
        if (iv < 0) {
            if (report) {
                error(diag::invalidShape(),
                      "op type dimension must be >= 0, found " +
                          std::to_string(iv),
                      expr->span);
            }
            return false;
        }
        out = Dim::literal(iv);
        return true;
    }
    if (iv < 1) {
        if (report) {
            error(diag::invalidShape(),
                  "tensor dimension must be >= 1, found " + std::to_string(iv),
                  expr->span);
        }
        return false;
    }
    out = Dim::literal(iv);
    return true;
}

bool Analyzer::evalTypeExpr(const TypeExpr& type, const std::string& mode,
                            TypeInfo& out, bool report) {
    if (type.dtype.empty()) {
        if (report) error(diag::typeMismatch(), "missing tensor dtype", type.span);
        out = TypeInfo::error();
        return false;
    }
    bool dtypeOk = false;
    if (mode == "tensor") dtypeOk = isTensorDeclDtype(type.dtype);
    else if (mode == "op") {
        dtypeOk = isGraphDtype(type.dtype) && type.dtype != "u32" &&
                  type.dtype != "bool";
    } else {
        dtypeOk = isGraphDtype(type.dtype);
    }
    if (type.dtype == "u32" || type.dtype == "bool") {
        dtypeOk = false;
    }
    if (!dtypeOk) {
        if (report) {
            std::string msg = "unsupported dtype '" + type.dtype + "'";
            if (type.dtype == "u32" || type.dtype == "bool") {
                msg += " in .qms v2.0";
            }
            error(diag::typeMismatch(), msg, type.span);
        }
        out = TypeInfo::error();
        return false;
    }
    ShapeInfo shape;
    shape.known = true;
    if (type.dims.empty()) {
        if (report) {
            error(diag::shapeMismatch(),
                  "tensor type must have rank 1..8; empty dimension list is not allowed",
                  type.span);
        }
        out = TypeInfo::tensor(ShapeInfo::unknown(), type.dtype);
        return false;
    }
    if (type.dims.size() > 8) {
        if (report) {
            error(diag::limitExceeded(), "tensor rank exceeds limit of 8",
                  type.span);
        }
        out = TypeInfo::tensor(ShapeInfo::unknown(), type.dtype);
        return false;
    }
    bool ok = true;
    for (const ExprPtr& dimExpr : type.dims) {
        Dim d;
        if (!evalDimExpr(dimExpr, mode, d, report, 0)) {
            ok = false;
            continue;
        }
        shape.dims.push_back(d);
    }
    out = TypeInfo::tensor(shape, type.dtype);
    return ok && dtypeOk;
}

// ---- tensor helpers -------------------------------------------------------

std::uint64_t Analyzer::dataSizeFor(const std::string& dtype,
                                    std::uint64_t elements) const {
    if (dtype == "f32" || dtype == "i32") return elements * 4ULL;
    if (dtype == "f16") return elements * 2ULL;
    if (dtype == "i8") return elements;
    if (dtype == "i4") return (elements + 1ULL) / 2ULL;
    return 0;
}

const TypeInfo& Analyzer::tensorSignature(const TensorDecl& decl,
                                          ModuleEnv* env) {
    auto it = tensorSigCache_.find(&decl);
    if (it != tensorSigCache_.end()) return it->second;
    (void)env;
    // Quietly derive from the type expression so imported tensors have a type
    // before their own file is validated in detail.
    ShapeInfo shape;
    shape.known = true;
    bool ok = true;
    for (const ExprPtr& dimExpr : decl.type.dims) {
        if (!dimExpr || dimExpr->kind == Expr::Kind::Wildcard) {
            ok = false;
            break;
        }
        EvalResult er = evalConstExpr(dimExpr);
        if (!er.ok || er.value.kind != Value::Kind::Int ||
            er.value.intValue < 1) {
            ok = false;
            break;
        }
        shape.dims.push_back(Dim::literal(er.value.intValue));
    }
    if (!ok) shape = ShapeInfo::unknown();
    TypeInfo tmp = TypeInfo::tensor(shape, decl.type.dtype);
    auto inserted = tensorSigCache_.emplace(&decl, std::move(tmp));
    return inserted.first->second;
}

std::string Analyzer::calleeName(const Expr& callee, bool& qualified,
                                 std::string& alias) const {
    qualified = false;
    alias.clear();
    if (callee.kind == Expr::Kind::Ident) return callee.name;
    if (callee.kind == Expr::Kind::Member) {
        if (callee.base && callee.base->kind == Expr::Kind::Ident) {
            qualified = true;
            alias = callee.base->name;
            return callee.name;
        }
    }
    return {};
}

const TensorDecl* Analyzer::findTensorByIdent(const std::string& name,
                                              Scope& scope) {
    auto lt = scope.localTensors.find(name);
    if (lt != scope.localTensors.end()) return lt->second;
    if (scope.env) {
        auto it = scope.env->importedTensors.find(name);
        if (it != scope.env->importedTensors.end()) return it->second;
    }
    return nullptr;
}

const TensorDecl* Analyzer::resolveTensorName(const Expr& expr, Scope& scope,
                                              bool report) {
    if (expr.kind == Expr::Kind::Ident) {
        const TensorDecl* t = findTensorByIdent(expr.name, scope);
        if (!t && report) {
            error(diag::unresolved(),
                  "unresolved tensor name '" + expr.name + "'", expr.span);
        }
        return t;
    }
    if (expr.kind == Expr::Kind::Member) {
        if (!expr.base || expr.base->kind != Expr::Kind::Ident) {
            if (report) {
                error(diag::unresolved(),
                      "invalid qualified tensor name; only alias.Name is allowed",
                      expr.span);
            }
            return nullptr;
        }
        const std::string& alias = expr.base->name;
        if (scope.env) {
            auto ait = scope.env->aliases.find(alias);
            if (ait != scope.env->aliases.end()) {
                auto tit = ait->second->exportTensors.find(expr.name);
                if (tit != ait->second->exportTensors.end()) return tit->second;
            }
        }
        if (report) {
            error(diag::unresolved(),
                  "unresolved qualified tensor name '" + alias + "." +
                      expr.name + "'",
                  expr.span);
        }
        return nullptr;
    }
    if (report) {
        error(diag::unresolved(),
              "expected a tensor name, found a non-identifier expression",
              expr.span);
    }
    return nullptr;
}

const OpDecl* Analyzer::findCompositeOp(const Expr& callee, Scope& scope,
                                        bool report) {
    bool qualified = false;
    std::string alias;
    std::string name = calleeName(callee, qualified, alias);
    if (name.empty()) {
        if (report) {
            error(diag::unknownOp(),
                  "invalid op callee expression", callee.span);
        }
        return nullptr;
    }
    if (qualified) {
        if (scope.env) {
            auto ait = scope.env->aliases.find(alias);
            if (ait != scope.env->aliases.end()) {
                auto oit = ait->second->exportOps.find(name);
                if (oit != ait->second->exportOps.end()) return oit->second;
            }
        }
        if (report) {
            error(diag::unresolved(),
                  "unresolved qualified op '" + alias + "." + name + "'",
                  callee.span);
        }
        return nullptr;
    }
    auto local = scope.localOps.find(name);
    if (local != scope.localOps.end()) return local->second;
    if (scope.env) {
        if (scope.env->program) {
            for (const OpDecl& op : scope.env->program->ops) {
                if (op.name == name) return &op;
            }
        }
        auto imp = scope.env->importedOps.find(name);
        if (imp != scope.env->importedOps.end()) return imp->second;
    }
    if (report) {
        error(diag::unknownOp(), "unknown op '" + name + "'", callee.span,
              "define a composite op or use a built-in op name");
    }
    return nullptr;
}

bool Analyzer::validateAttrValue(const OpAttributeInfo& attr, const Value& v,
                                 const std::string& opName, const Span& span,
                                 bool report) {
    auto fail = [&](const std::string& why) {
        if (report) {
            error(diag::invalidValue(),
                  "invalid value for attribute '" + attr.name + "' of op '" +
                      opName + "': " + why,
                  span);
        }
        return false;
    };
    Value converted = v;
    switch (attr.type.kind) {
        case TypeInfo::Kind::Bool:
            if (v.kind != Value::Kind::Bool) {
                return fail("expected bool, found " + v.toString());
            }
            break;
        case TypeInfo::Kind::Int:
            if (v.kind != Value::Kind::Int) {
                return fail("expected integer, found " + v.toString());
            }
            break;
        case TypeInfo::Kind::Float:
            if (v.kind == Value::Kind::Int) {
                double d = static_cast<double>(v.intValue);
                if (std::fabs(d) > 9007199254740992.0 ||
                    static_cast<std::int64_t>(d) != v.intValue) {
                    return fail("integer value is not exactly representable as a float");
                }
                converted = Value::makeFloat(d);
            } else if (v.kind != Value::Kind::Float) {
                return fail("expected number, found " + v.toString());
            } else if (!std::isfinite(v.floatValue)) {
                return fail("expected a finite number");
            }
            break;
        case TypeInfo::Kind::String:
            if (v.kind != Value::Kind::String) {
                return fail("expected string, found " + v.toString());
            }
            break;
        case TypeInfo::Kind::List:
        case TypeInfo::Kind::Shape: {
            if (v.kind != Value::Kind::List) {
                return fail("expected an array, found " + v.toString());
            }
            for (const Value& item : v.list) {
                if (item.kind != Value::Kind::Int) {
                    return fail("array elements must be integers");
                }
                if (!attr.type.elements.empty() &&
                    attr.type.elements[0].kind != TypeInfo::Kind::Any &&
                    attr.type.elements[0].kind != TypeInfo::Kind::Int) {
                    // Only integer arrays exist in the v2 builtin schema.
                }
            }
            break;
        }
        default:
            break;
    }
    if (!attr.allowed.empty() && v.kind == Value::Kind::String) {
        if (std::find(attr.allowed.begin(), attr.allowed.end(),
                      v.stringValue) == attr.allowed.end()) {
            return fail("must be one of " +
                        joinStrings(attr.allowed, ", ") + "; found '" +
                        v.stringValue + "'");
        }
    }
    if (converted.kind == Value::Kind::Int) {
        double d = static_cast<double>(converted.intValue);
        if (attr.hasMin && d < attr.minValue) {
            return fail("value is below minimum");
        }
        if (attr.hasMax && d > attr.maxValue) {
            return fail("value is above maximum");
        }
        if (attr.positive && converted.intValue <= 0) {
            return fail("value must be > 0");
        }
        if (attr.nonNegative && converted.intValue < 0) {
            return fail("value must be >= 0");
        }
    } else if (converted.kind == Value::Kind::Float) {
        if (!std::isfinite(converted.floatValue)) {
            return fail("value must be finite");
        }
        if (attr.hasMin && converted.floatValue < attr.minValue) {
            return fail("value is below minimum");
        }
        if (attr.hasMax && converted.floatValue > attr.maxValue) {
            return fail("value is above maximum");
        }
        if (attr.positive && !(converted.floatValue > 0.0)) {
            return fail("value must be > 0");
        }
        if (attr.nonNegative && converted.floatValue < 0.0) {
            return fail("value must be >= 0");
        }
    }
    return true;
}

bool Analyzer::validateAttributes(const OpSignature& sig,
                                  const std::vector<Attribute>& attrs,
                                  const std::string& opName,
                                  std::map<std::string, Value>& out,
                                  bool report) {
    out.clear();
    std::set<std::string> seen;
    auto findByAttr = [&](const std::string& name) -> const OpAttributeInfo* {
        for (const OpAttributeInfo& a : sig.attributes) {
            if (a.name == name) return &a;
        }
        return nullptr;
    };
    for (const Attribute& attr : attrs) {
        if (!seen.insert(attr.name).second) {
            if (report) {
                error(diag::duplicate(),
                      "duplicate attribute '" + attr.name + "' on op '" +
                          opName + "'",
                      attr.span);
            }
            continue;
        }
        const OpAttributeInfo* info = findByAttr(attr.name);
        if (!info) {
            std::vector<std::string> allowed;
            for (const OpAttributeInfo& a : sig.attributes) {
                allowed.push_back(a.name);
            }
            if (report) {
                error(diag::unknownAttr(),
                      "unknown attribute '" + attr.name + "' for op '" +
                          opName + "'",
                      attr.span,
                      allowed.empty() ? std::string()
                                      : "allowed attributes: " +
                                            joinStrings(allowed, ", "));
            }
            continue;
        }
        if (!attr.value) continue;
        EvalResult r = evalConstExpr(attr.value);
        if (!r.ok) {
            if (report) {
                error(r.code.empty() ? diag::constEval() : r.code,
                      "attribute '" + attr.name + "': " + r.message,
                      attr.span);
            }
            continue;
        }
        if (validateAttrValue(*info, r.value, opName, attr.span, report)) {
            // Normalize numeric int->float conversion for float attrs.
            if (info->type.kind == TypeInfo::Kind::Float &&
                r.value.kind == Value::Kind::Int) {
                out[attr.name] =
                    Value::makeFloat(static_cast<double>(r.value.intValue));
            } else {
                out[attr.name] = r.value;
            }
        }
    }
    for (const OpAttributeInfo& info : sig.attributes) {
        if (seen.find(info.name) != seen.end()) continue;
        if (info.required) {
            if (report) {
                error(diag::missingAttr(),
                      "missing required attribute '" + info.name + "' for op '" +
                          opName + "'",
                      Span{});
            }
        } else if (info.hasDefault) {
            out[info.name] = info.defaultValue;
        }
    }
    return true;
}

bool Analyzer::requireTensorArg(const std::string& op, std::size_t idx,
                                const std::string& pname, const TypeInfo& t,
                                const Span& span, bool report) {
    if (t.kind == TypeInfo::Kind::Error || t.kind == TypeInfo::Kind::Unknown) {
        return true; // suppress cascading errors
    }
    if (t.kind != TypeInfo::Kind::Tensor) {
        if (report) {
            error(diag::typeMismatch(),
                  "argument " + std::to_string(idx) + " ('" + pname +
                      "') of op '" + op + "' must be a tensor",
                  span);
        }
        return false;
    }
    return true;
}

bool Analyzer::requireFloatOrQuant(const std::string& op,
                                   const std::string& pname,
                                   const TypeInfo& t, const Span& span,
                                   bool report) {
    if (t.kind == TypeInfo::Kind::Error || t.kind == TypeInfo::Kind::Unknown) {
        return true;
    }
    if (t.kind != TypeInfo::Kind::Tensor) return true;
    if (!isFloatOrQuantDtype(t.name)) {
        if (report) {
            error(diag::shapeMismatch(),
                  "op '" + op + "' input '" + pname +
                      "' expects a float dtype (f32/f16) or a quantized i8/i4 tensor",
                  span);
        }
        return false;
    }
    return true;
}

bool Analyzer::normalizeAxis(std::int64_t axis, int rank, int& out,
                             const std::string& op, const Span& span,
                             bool report) {
    std::int64_t a = axis;
    if (a < 0) a += rank;
    if (a < 0 || a >= rank) {
        if (report) {
            error(diag::invalidValue(),
                  "axis " + std::to_string(axis) + " is out of range for rank " +
                      std::to_string(rank) + " in op '" + op + "'",
                  span);
        }
        return false;
    }
    out = static_cast<int>(a);
    return true;
}

// ---- meta and tokenizer ---------------------------------------------------

void Analyzer::validateMeta(const ModelDecl& model, bool record) {
    if (!model.hasMeta) return;
    std::set<std::string> seen;
    std::map<std::string, Value> values;
    auto reserved = [](const std::string& key) {
        if (key.compare(0, 4, "qms.") == 0) return true;
        if (key.compare(0, 5, "qwan.") == 0) return true;
        if (key.compare(0, 9, "compiler.") == 0) return true;
        if (key.compare(0, 10, "migration.") == 0) return true;
        if (key.compare(0, 10, "tokenizer.") == 0) return true;
        return key == "format.version" || key == "model.name" ||
               key == "graph.name";
    };
    for (const MetaEntry& entry : model.meta) {
        if (!seen.insert(entry.key).second) {
            error(diag::duplicate(),
                  "duplicate meta key '" + entry.key + "'", entry.span);
            continue;
        }
        if (reserved(entry.key)) {
            error(diag::invalidValue(),
                  "meta key '" + entry.key +
                      "' is reserved for compiler use in v2.0",
                  entry.span);
            continue;
        }
        if (!entry.value) continue;
        EvalResult r = evalConstExpr(entry.value);
        if (!r.ok) {
            error(diag::invalidValue(),
                  "meta value for '" + entry.key + "' must be a literal: " +
                      r.message,
                  entry.span);
            continue;
        }
        const Value& v = r.value;
        if (v.kind == Value::Kind::Null) {
            error(diag::invalidValue(),
                  "meta value for '" + entry.key + "' cannot be null",
                  entry.span);
            continue;
        }
        if (v.kind == Value::Kind::Float && !std::isfinite(v.floatValue)) {
            error(diag::invalidValue(),
                  "meta value for '" + entry.key + "' must be finite",
                  entry.span);
            continue;
        }
        if (v.kind == Value::Kind::String && !isValidUtf8(v.stringValue)) {
            error(diag::invalidValue(),
                  "meta string value for '" + entry.key +
                      "' is not valid UTF-8",
                  entry.span);
            continue;
        }
        values[entry.key] = v;
    }
    if (record) {
        result_.hasMeta = true;
        result_.meta = std::move(values);
        result_.modelConfig = result_.meta;
    }
}

void Analyzer::validateTokenizer(const ModelDecl& model, bool record) {
    if (!model.hasTokenizer) return;
    std::set<std::string> seen;
    std::map<std::string, Value> raw;
    static const std::set<std::string> keys = {
        "vocab_size",    "mode",          "normalization", "merge_count",
        "max_token_len", "byte_fallback", "parse_special", "add_bos",
        "add_eos"};
    for (const MetaEntry& entry : model.tokenizer) {
        if (!seen.insert(entry.key).second) {
            error(diag::duplicate(),
                  "duplicate tokenizer key '" + entry.key + "'", entry.span);
            continue;
        }
        if (keys.find(entry.key) == keys.end()) {
            error(diag::unknownAttr(),
                  "unknown tokenizer key '" + entry.key + "'", entry.span,
                  "valid keys: vocab_size, mode, normalization, merge_count, "
                  "max_token_len, byte_fallback, parse_special, add_bos, add_eos");
            continue;
        }
        if (!entry.value) continue;
        EvalResult r = evalConstExpr(entry.value);
        if (!r.ok) {
            error(r.code.empty() ? diag::invalidValue() : r.code,
                  "tokenizer key '" + entry.key + "': " + r.message,
                  entry.span);
            continue;
        }
        raw[entry.key] = r.value;
    }

    auto getInt = [&](const std::string& key, std::int64_t def, bool& present)
        -> std::int64_t {
        present = raw.find(key) != raw.end();
        if (!present) return def;
        const Value& v = raw[key];
        if (v.kind != Value::Kind::Int) {
            error(diag::invalidValue(),
                  "tokenizer key '" + key + "' must be an integer",
                  model.span);
            return def;
        }
        return v.intValue;
    };
    auto getBool = [&](const std::string& key, bool def) -> bool {
        auto it = raw.find(key);
        if (it == raw.end()) return def;
        if (it->second.kind != Value::Kind::Bool) {
            error(diag::invalidValue(),
                  "tokenizer key '" + key + "' must be a boolean",
                  model.span);
            return def;
        }
        return it->second.boolValue;
    };
    auto getString = [&](const std::string& key,
                         const std::string& def) -> std::string {
        auto it = raw.find(key);
        if (it == raw.end()) return def;
        if (it->second.kind != Value::Kind::String) {
            error(diag::invalidValue(),
                  "tokenizer key '" + key + "' must be a string",
                  model.span);
            return def;
        }
        return it->second.stringValue;
    };

    bool hasVocab = false;
    std::int64_t vocab = getInt("vocab_size", 0, hasVocab);
    if (!hasVocab) {
        error(diag::trainError(),
              "tokenizer is missing required key 'vocab_size'", model.span);
    } else if (vocab < 268 || vocab > 1048576) {
        if (vocab > 1048576) {
            error(diag::limitExceeded(),
                  "tokenizer vocab_size exceeds limit 1048576", model.span);
        } else {
            error(diag::invalidValue(),
                  "tokenizer vocab_size must be in [268, 1048576]",
                  model.span);
        }
    }
    std::string mode = getString("mode", "unigram");
    if (mode != "unigram" && mode != "bpe") {
        error(diag::invalidValue(),
              "tokenizer mode must be 'unigram' or 'bpe', found '" + mode + "'",
              model.span);
    }
    std::string norm = getString("normalization", "nfkc_v1");
    if (norm != "nfkc_v1" && norm != "none") {
        error(diag::invalidValue(),
              "tokenizer normalization must be 'nfkc_v1' or 'none', found '" +
                  norm + "'",
              model.span);
    }
    bool hasMerge = false;
    std::int64_t merge =
        getInt("merge_count", hasVocab ? vocab - 268 : 0, hasMerge);
    if (merge < 0 || (hasVocab && merge > vocab - 268)) {
        error(diag::invalidValue(),
              "tokenizer merge_count must be in [0, vocab_size - 268]",
              model.span);
    }
    if (hasVocab && vocab != 268 + merge) {
        error(diag::invalidValue(),
              "tokenizer vocab_size must equal 268 + merge_count (" +
                  std::to_string(268 + merge) + "), found " +
                  std::to_string(vocab),
              model.span);
    }
    bool hasMax = false;
    std::int64_t maxTok = getInt("max_token_len", 100, hasMax);
    if (maxTok < 1 || maxTok > 4096) {
        error(diag::invalidValue(),
              "tokenizer max_token_len must be in [1, 4096]", model.span);
    }
    bool byteFallback = getBool("byte_fallback", true);
    if (!byteFallback) {
        error(diag::invalidValue(),
              "tokenizer byte_fallback must be true in v2.0", model.span);
    }
    bool parseSpecial = getBool("parse_special", false);
    bool addBos = getBool("add_bos", false);
    bool addEos = getBool("add_eos", false);
    (void)hasMerge;
    (void)hasMax;

    if (record) {
        result_.hasTokenizer = true;
        result_.tokenizerConfig["vocab_size"] = Value::makeInt(vocab);
        result_.tokenizerConfig["mode"] = Value::makeString(mode);
        result_.tokenizerConfig["normalization"] = Value::makeString(norm);
        result_.tokenizerConfig["merge_count"] = Value::makeInt(merge);
        result_.tokenizerConfig["max_token_len"] = Value::makeInt(maxTok);
        result_.tokenizerConfig["byte_fallback"] = Value::makeBool(byteFallback);
        result_.tokenizerConfig["parse_special"] = Value::makeBool(parseSpecial);
        result_.tokenizerConfig["add_bos"] = Value::makeBool(addBos);
        result_.tokenizerConfig["add_eos"] = Value::makeBool(addEos);
    }
}

// ---- tensor data / quant validation --------------------------------------

bool Analyzer::resolveDataPath(const std::string& spec, const Span& span,
                               std::string& resolved, bool report) {
    if (spec.empty()) {
        if (report) error(diag::invalidImport(), "data path must not be empty", span);
        return false;
    }
    if (containsNul(spec)) {
        if (report) {
            error(diag::invalidImport(),
                  "data path must not contain NUL bytes", span);
        }
        return false;
    }
    if (looksLikeUrl(spec)) {
        if (report) {
            error(diag::invalidImport(),
                  "data path '" + spec + "' must be a local file, not a URL",
                  span);
        }
        return false;
    }
    if (isAbsPath(spec) && !options_.allowAbsolutePaths) {
        if (report) {
            error(diag::invalidImport(),
                  "absolute data path '" + spec + "' is not allowed", span);
        }
        return false;
    }
    if (isAbsPath(spec)) resolved = normalizePathSimple(spec);
    else resolved = joinPath(dirOf(file_), spec);
    return true;
}

bool Analyzer::validateFileInit(const std::vector<CallArg>& args,
                                const std::string& context,
                                std::uint64_t requiredBytes,
                                const std::string& expectedFormat,
                                const std::string& dtypeForFormat,
                                std::string* outBytes, bool report) {
    bool havePath = false;
    std::string pathSpec;
    Span pathSpan;
    std::map<std::string, Value> named;
    std::map<std::string, Span> namedSpans;
    for (const CallArg& arg : args) {
        if (arg.name.empty()) {
            if (havePath) {
                if (report) {
                    error(diag::tensorError(),
                          context + ": file() accepts exactly one positional path",
                          arg.span);
                }
                continue;
            }
            if (!arg.value) continue;
            EvalResult r = evalConstExpr(arg.value);
            if (!r.ok || r.value.kind != Value::Kind::String) {
                if (report) {
                    error(diag::tensorError(),
                          context + ": file path must be a string literal",
                          arg.span);
                }
                continue;
            }
            havePath = true;
            pathSpec = r.value.stringValue;
            pathSpan = arg.span;
            // Substitute the source span for path errors where possible.
            if (arg.value->span.begin.line > 0) pathSpan = arg.value->span;
            continue;
        }
        if (named.find(arg.name) != named.end()) {
            if (report) {
                error(diag::duplicate(),
                      context + ": duplicate file argument '" + arg.name + "'",
                      arg.span);
            }
            continue;
        }
        if (!arg.value) continue;
        EvalResult r = evalConstExpr(arg.value);
        if (!r.ok) {
            if (report) error(r.code.empty() ? diag::invalidValue() : r.code,
                              context + ": file argument '" + arg.name +
                                  "': " + r.message,
                              arg.span);
            continue;
        }
        named[arg.name] = r.value;
        namedSpans[arg.name] = arg.span;
    }
    static const std::set<std::string> allowedKeys = {
        "offset", "format", "layout", "crc32c", "length"};
    for (const auto& kv : named) {
        if (allowedKeys.find(kv.first) == allowedKeys.end()) {
            if (report) {
                error(diag::unknownAttr(),
                      context + ": unknown file argument '" + kv.first + "'",
                      namedSpans[kv.first],
                      "valid arguments: offset, format, layout, crc32c, length");
            }
        }
    }
    if (!havePath) {
        if (report) {
            error(diag::missingAttr(),
                  context + ": file() requires a file path string", Span{});
        }
        return false;
    }
    std::string resolved;
    if (!resolveDataPath(pathSpec, pathSpan, resolved, report)) return false;

    std::int64_t offset = 0;
    if (named.count("offset")) {
        const Value& v = named["offset"];
        if (v.kind != Value::Kind::Int || v.intValue < 0) {
            if (report) {
                error(diag::invalidValue(),
                      context + ": offset must be an integer >= 0",
                      namedSpans["offset"]);
            }
            return false;
        }
        offset = v.intValue;
    }
    std::string format = "raw";
    bool formatGiven = false;
    if (named.count("format")) {
        const Value& v = named["format"];
        if (v.kind != Value::Kind::String) {
            if (report) {
                error(diag::invalidValue(),
                      context + ": format must be a string",
                      namedSpans["format"]);
            }
            return false;
        }
        format = v.stringValue;
        formatGiven = true;
    }
    if (named.count("layout")) {
        const Value& v = named["layout"];
        if (v.kind != Value::Kind::String ||
            (v.stringValue != "row_major")) {
            if (report) {
                error(diag::quantError(),
                      context + ": layout must be 'row_major' in v2.0",
                      namedSpans["layout"]);
            }
            return false;
        }
    }
    if (named.count("length")) {
        const Value& v = named["length"];
        if (v.kind != Value::Kind::Int || v.intValue < 0) {
            if (report) {
                error(diag::invalidValue(),
                      context + ": length must be an integer >= 0",
                      namedSpans["length"]);
            }
            return false;
        }
        if (static_cast<std::uint64_t>(v.intValue) != requiredBytes) {
            if (report) {
                error(diag::quantError(),
                      context + ": length " + std::to_string(v.intValue) +
                          " does not equal required byte size " +
                          std::to_string(requiredBytes),
                      namedSpans["length"]);
            }
            return false;
        }
    }
    if (formatGiven) {
        bool okFormat = false;
        if (!expectedFormat.empty()) {
            okFormat = (format == expectedFormat);
        } else {
            okFormat = (format == "raw" || format == "f32" ||
                        format == "f16" || format == "i8" ||
                        format == "i4" || format == "i32" ||
                        format == "u8");
            if (okFormat && format != "raw" && !dtypeForFormat.empty() &&
                format != dtypeForFormat) {
                okFormat = false;
            }
            if (format == "u8" && dtypeForFormat != "u8") okFormat = false;
        }
        if (!okFormat) {
            if (report) {
                error(diag::quantError(),
                      context + ": format '" + format +
                          "' does not match expected format '" +
                          (expectedFormat.empty() ? dtypeForFormat
                                                  : expectedFormat) +
                          "'",
                      namedSpans["format"]);
            }
            return false;
        }
    }
    std::int64_t crcExpected = 0;
    bool hasCrc = false;
    if (named.count("crc32c")) {
        const Value& v = named["crc32c"];
        if (v.kind != Value::Kind::Int || v.intValue < 0 ||
            v.intValue > 0xFFFFFFFFLL) {
            if (report) {
                error(diag::invalidValue(),
                      context + ": crc32c must be an integer in [0, 2^32-1]",
                      namedSpans["crc32c"]);
            }
            return false;
        }
        hasCrc = true;
        crcExpected = v.intValue;
    }

    std::string contents;
    if (!readWholeFile(resolved, options_.fileReader, contents)) {
        if (report) {
            error(diag::ioError(),
                  context + ": cannot read data file '" + pathSpec + "'",
                  pathSpan);
        }
        return false;
    }
    std::uint64_t start = static_cast<std::uint64_t>(offset);
    if (start > contents.size() ||
        requiredBytes > contents.size() - start) {
        if (report) {
            error(diag::ioError(),
                  context + ": data file '" + pathSpec +
                      "' is too small for offset " + std::to_string(offset) +
                      " and " + std::to_string(requiredBytes) + " bytes",
                  pathSpan);
        }
        return false;
    }
    std::string slice = contents.substr(static_cast<std::size_t>(start),
                                        static_cast<std::size_t>(requiredBytes));
    if (hasCrc) {
        std::uint32_t actual = crc32cBytes(slice);
        if (static_cast<std::uint64_t>(actual) !=
            static_cast<std::uint64_t>(crcExpected)) {
            if (report) {
                error(diag::ioError(),
                      context + ": CRC32C mismatch for '" + pathSpec + "'",
                      pathSpan);
            }
            return false;
        }
    }
    if (outBytes) *outBytes = std::move(slice);
    return true;
}

bool Analyzer::validateConstLiteral(const Value& v, const std::string& dtype,
                                    const std::string& context,
                                    const Span& span, bool report) {
    if (v.kind != Value::Kind::Int && v.kind != Value::Kind::Float) {
        if (report) {
            error(diag::tensorError(),
                  context + ": expected a numeric literal", span);
        }
        return false;
    }
    if (isFloatDtype(dtype)) {
        double d = v.kind == Value::Kind::Int
                       ? static_cast<double>(v.intValue)
                       : v.floatValue;
        if (!std::isfinite(d)) {
            if (report) {
                error(diag::tensorError(),
                      context + ": value must be finite", span);
            }
            return false;
        }
        if (dtype == "f16" && std::fabs(d) > 65504.0) {
            if (report) {
                error(diag::tensorError(),
                      context + ": value overflows f16 range", span);
            }
            return false;
        }
        if (dtype == "f32" &&
            std::fabs(d) >
                static_cast<double>(std::numeric_limits<float>::max())) {
            if (report) {
                error(diag::tensorError(),
                      context + ": value overflows f32 range", span);
            }
            return false;
        }
        return true;
    }
    std::int64_t iv = 0;
    if (v.kind == Value::Kind::Int) {
        iv = v.intValue;
    } else {
        double d = v.floatValue;
        if (!std::isfinite(d) || std::floor(d) != d) {
            if (report) {
                error(diag::tensorError(),
                      context + ": integer dtype requires an integral value",
                      span);
            }
            return false;
        }
        if (d < static_cast<double>(std::numeric_limits<std::int64_t>::min()) ||
            d > static_cast<double>(std::numeric_limits<std::int64_t>::max())) {
            if (report) {
                error(diag::tensorError(),
                      context + ": value is out of integer range", span);
            }
            return false;
        }
        iv = static_cast<std::int64_t>(d);
    }
    std::int64_t lo = std::numeric_limits<std::int64_t>::min();
    std::int64_t hi = std::numeric_limits<std::int64_t>::max();
    if (dtype == "i4") { lo = -8; hi = 7; }
    else if (dtype == "i8") { lo = -128; hi = 127; }
    else if (dtype == "i32") { lo = -2147483648LL; hi = 2147483647LL; }
    if (iv < lo || iv > hi) {
        if (report) {
            error(diag::tensorError(),
                  context + ": value " + std::to_string(iv) +
                      " is outside dtype range [" + std::to_string(lo) + ", " +
                      std::to_string(hi) + "]",
                  span);
        }
        return false;
    }
    return true;
}

bool Analyzer::validateInlineElement(const Value& v, const std::string& dtype,
                                     const std::string& context,
                                     const Span& span, bool report) {
    return validateConstLiteral(v, dtype, context, span, report);
}

bool Analyzer::validateQuantData(const QuantData& data, const TensorDecl& decl,
                                 bool isScales, std::int64_t count,
                                 const std::string& dtype) {
    const std::string what = isScales ? "scales" : "zero_points";
    const std::string context = "tensor '" + decl.name + "' quant " + what;
    if (data.kind == QuantData::Kind::None) return false;
    auto checkValue = [&](const Value& v, const Span& span) -> bool {
        if (isScales) {
            if (v.kind != Value::Kind::Int && v.kind != Value::Kind::Float) {
                error(diag::quantError(),
                      context + ": scale must be a numeric literal", span);
                return false;
            }
            double d = v.kind == Value::Kind::Float
                           ? v.floatValue
                           : static_cast<double>(v.intValue);
            if (!std::isfinite(d) || !(d > 0.0)) {
                error(diag::quantError(),
                      context + ": every scale must be finite and > 0", span);
                return false;
            }
            return true;
        }
        if (v.kind != Value::Kind::Int) {
            error(diag::quantError(),
                  context + ": zero point must be an integer", span);
            return false;
        }
        std::int64_t lo = dtype == "i4" ? -8 : -128;
        std::int64_t hi = dtype == "i4" ? 7 : 127;
        if (v.intValue < lo || v.intValue > hi) {
            error(diag::quantError(),
                  context + ": zero point " + std::to_string(v.intValue) +
                      " is outside [" + std::to_string(lo) + ", " +
                      std::to_string(hi) + "]",
                  span);
            return false;
        }
        return true;
    };
    if (data.kind == QuantData::Kind::Const) {
        if (!data.literal) {
            error(diag::quantError(), context + ": missing constant literal",
                  data.span);
            return false;
        }
        EvalResult r = evalConstExpr(data.literal);
        if (!r.ok) {
            error(r.code.empty() ? diag::constEval() : r.code,
                  context + ": " + r.message, data.span);
            return false;
        }
        return checkValue(r.value, data.span);
    }
    if (data.kind == QuantData::Kind::Inline) {
        if (static_cast<std::int64_t>(data.elements.size()) != count) {
            error(diag::quantError(),
                  context + ": expected " + std::to_string(count) +
                      " values, found " +
                      std::to_string(data.elements.size()),
                  data.span);
            return false;
        }
        bool ok = true;
        for (const ExprPtr& e : data.elements) {
            EvalResult r = evalConstExpr(e);
            if (!r.ok) {
                error(r.code.empty() ? diag::constEval() : r.code,
                      context + ": " + r.message,
                      e ? e->span : data.span);
                ok = false;
                continue;
            }
            if (!checkValue(r.value, e ? e->span : data.span)) ok = false;
        }
        return ok;
    }
    // File-backed quant data.
    std::uint64_t bytes = static_cast<std::uint64_t>(count) * 4ULL;
    std::string raw;
    if (!validateFileInit(data.args, context, bytes,
                          isScales ? "f32" : "i32", "", &raw, true)) {
        return false;
    }
    bool ok = true;
    for (std::int64_t i = 0; i < count; ++i) {
        std::size_t off = static_cast<std::size_t>(i) * 4u;
        if (isScales) {
            float f = 0.0f;
            std::uint32_t bits = 0;
            std::memcpy(&bits, raw.data() + off, 4);
            std::memcpy(&f, &bits, 4);
            if (!std::isfinite(f) || !(f > 0.0f)) {
                error(diag::quantError(),
                      context + ": file contains a non-positive or non-finite scale",
                      data.span);
                ok = false;
                break;
            }
        } else {
            std::int32_t iv = 0;
            std::memcpy(&iv, raw.data() + off, 4);
            std::int64_t lo = dtype == "i4" ? -8 : -128;
            std::int64_t hi = dtype == "i4" ? 7 : 127;
            if (iv < lo || iv > hi) {
                error(diag::quantError(),
                      context + ": file contains a zero point outside dtype range",
                      data.span);
                ok = false;
                break;
            }
        }
    }
    return ok;
}

void Analyzer::validateQuantClause(const TensorDecl& decl,
                                   const ShapeInfo& shape,
                                   const std::string& dtype,
                                   TensorCheckState& st) {
    const QuantClause& clause = decl.quant;
    st.quantized = true;
    st.quantValid = true;
    if (clause.spec.scheme == QuantSpec::Scheme::None) {
        error(diag::quantError(),
              "tensor '" + decl.name + "' has an invalid quant scheme",
              clause.span);
        st.quantValid = false;
        return;
    }
    std::int64_t count = 1;
    const int rank = static_cast<int>(shape.dims.size());
    auto getNamedArg = [&](const std::string& key, const Span& span,
                           bool& present) -> std::int64_t {
        present = false;
        for (const CallArg& arg : clause.spec.args) {
            if (arg.name == key) {
                present = true;
                if (!arg.value) return 0;
                EvalResult r = evalConstExpr(arg.value);
                if (!r.ok || r.value.kind != Value::Kind::Int) {
                    error(diag::quantError(),
                          "quantization argument '" + key +
                              "' must be a constant integer",
                          arg.span);
                    st.quantValid = false;
                    return 0;
                }
                return r.value.intValue;
            }
        }
        (void)span;
        return 0;
    };
    for (const CallArg& arg : clause.spec.args) {
        if (arg.name != "axis" && arg.name != "group_size") {
            error(diag::unknownAttr(),
                  "unknown quantization argument '" + arg.name + "'",
                  arg.span,
                  "valid arguments: axis, group_size");
        }
    }
    if (clause.spec.scheme == QuantSpec::Scheme::PerTensor) {
        if (!clause.spec.args.empty()) {
            error(diag::unknownAttr(),
                  "per_tensor quantization does not accept arguments",
                  clause.spec.span);
        }
        count = 1;
        st.scheme = "per_tensor";
    } else if (clause.spec.scheme == QuantSpec::Scheme::PerChannel) {
        bool hasAxis = false;
        std::int64_t axis = getNamedArg("axis", clause.spec.span, hasAxis);
        if (!hasAxis) {
            error(diag::missingAttr(),
                  "per_channel quantization requires 'axis'", clause.spec.span);
            st.quantValid = false;
            return;
        }
        if (rank == 0 || axis < 0 || axis >= rank) {
            error(diag::quantError(),
                  "quantization axis " + std::to_string(axis) +
                      " is out of range for tensor rank " +
                      std::to_string(rank),
                  clause.spec.span);
            st.quantValid = false;
            return;
        }
        if (!shape.dims[static_cast<std::size_t>(axis)].isKnown()) {
            error(diag::quantError(),
                  "quantization axis dimension must be statically known",
                  clause.spec.span);
            st.quantValid = false;
            return;
        }
        count = shape.dims[static_cast<std::size_t>(axis)].value;
        st.scheme = "per_channel";
    } else if (clause.spec.scheme == QuantSpec::Scheme::PerGroup) {
        bool hasAxis = false;
        bool hasGroup = false;
        std::int64_t axis = getNamedArg("axis", clause.spec.span, hasAxis);
        std::int64_t group =
            getNamedArg("group_size", clause.spec.span, hasGroup);
        if (!hasAxis) {
            error(diag::missingAttr(),
                  "per_group quantization requires 'axis'", clause.spec.span);
            st.quantValid = false;
            return;
        }
        if (!hasGroup) {
            error(diag::missingAttr(),
                  "per_group quantization requires 'group_size'",
                  clause.spec.span);
            st.quantValid = false;
            return;
        }
        if (rank == 0 || axis != rank - 1) {
            error(diag::quantError(),
                  "per_group quantization axis must equal rank - 1 (" +
                      std::to_string(rank - 1) + ")",
                  clause.spec.span);
            st.quantValid = false;
            return;
        }
        if (group < 16 || group > 1024 || (group & (group - 1)) != 0) {
            error(diag::quantError(),
                  "group_size must be a power of two in [16, 1024]",
                  clause.spec.span);
            st.quantValid = false;
            return;
        }
        const Dim& last = shape.dims.back();
        if (!last.isKnown()) {
            error(diag::quantError(),
                  "per_group last dimension must be statically known",
                  clause.spec.span);
            st.quantValid = false;
            return;
        }
        count = (last.value + group - 1) / group;
        st.scheme = "per_group";
    }
    st.quantCount = count;
    bool okScales =
        validateQuantData(clause.scales, decl, true, count, dtype);
    bool okZeros =
        validateQuantData(clause.zeroPoints, decl, false, count, dtype);
    if (!okScales || !okZeros) st.quantValid = false;
    if (!st.quantValid) quantBad_.insert(&decl);
}

void Analyzer::validateTensor(const TensorDecl& decl, bool record) {
    if (decl.name.empty()) return;
    TypeInfo type;
    bool typeOk = evalTypeExpr(decl.type, "tensor", type, true);
    if (typeOk) {
        tensorSigCache_[&decl] = type;
    }
    const std::string dtype = decl.type.dtype;
    ShapeInfo shape = type.shape;
    if (shape.known && shape.dims.size() > 8) {
        error(diag::limitExceeded(), "tensor rank exceeds limit of 8",
              decl.type.span);
    }
    std::uint64_t elements = 1;
    bool elementsKnown = shape.known && !shape.dims.empty();
    for (const Dim& d : shape.dims) {
        if (!d.isKnown()) {
            elementsKnown = false;
            break;
        }
        if (d.value < 1) {
            elementsKnown = false;
            continue;
        }
        if (elements > (1ULL << 48) / static_cast<std::uint64_t>(d.value)) {
            error(diag::limitExceeded(),
                  "tensor '" + decl.name +
                      "' exceeds maximum element count 2^48",
                  decl.span);
            elementsKnown = false;
            break;
        }
        elements *= static_cast<std::uint64_t>(d.value);
    }
    if (elementsKnown && elements > (1ULL << 48)) {
        error(diag::limitExceeded(),
              "tensor '" + decl.name + "' exceeds maximum element count 2^48",
              decl.span);
        elementsKnown = false;
    }
    if (!isTensorDeclDtype(dtype)) {
        if (dtype == "u32" || dtype == "bool") {
            error(diag::typeMismatch(),
                  "dtype '" + dtype + "' is not supported in .qms v2.0",
                  decl.type.span);
        }
    }

    TensorCheckState st;
    bool needsQuant = isQuantDtype(dtype);
    if (needsQuant && !decl.hasQuant) {
        error(diag::quantError(),
              "tensor '" + decl.name + "' of dtype " + dtype +
                  " requires a quant clause",
              decl.span);
        st.quantized = true;
        st.quantValid = false;
        quantBad_.insert(&decl);
    } else if (!needsQuant && decl.hasQuant) {
        error(diag::quantError(),
              "quant clause is forbidden for dtype " + dtype + " tensor '" +
                  decl.name + "'",
              decl.span);
        st.quantized = true;
        st.quantValid = false;
        quantBad_.insert(&decl);
    } else if (decl.hasQuant && needsQuant) {
        validateQuantClause(decl, shape, dtype, st);
    }

    const TensorInit& init = decl.init;
    if (init.kind != TensorInit::Kind::Error) {
        if (init.kind == TensorInit::Kind::Const) {
            if (!init.literal) {
                error(diag::tensorError(),
                      "const initializer for tensor '" + decl.name +
                          "' requires a literal",
                      init.span);
            } else {
                EvalResult r = evalConstExpr(init.literal);
                if (!r.ok) {
                    error(diag::tensorError(),
                          "const initializer for tensor '" + decl.name +
                              "': " + r.message,
                          init.span);
                } else if (isTensorDeclDtype(dtype)) {
                    validateConstLiteral(r.value, dtype,
                                         "tensor '" + decl.name + "' const",
                                         init.span, true);
                }
            }
        } else if (init.kind == TensorInit::Kind::Inline) {
            if (init.elements.size() > 65536) {
                error(diag::limitExceeded(),
                      "tensor '" + decl.name +
                          "' inline initializer exceeds 65536 elements",
                      init.span);
            }
            if (elementsKnown &&
                init.elements.size() != static_cast<std::size_t>(elements)) {
                error(diag::quantError(),
                      "tensor '" + decl.name + "' inline initializer has " +
                          std::to_string(init.elements.size()) +
                          " elements, expected " +
                          std::to_string(elements),
                      init.span);
            }
            if (isTensorDeclDtype(dtype)) {
                for (const ExprPtr& e : init.elements) {
                    EvalResult r = evalConstExpr(e);
                    if (!r.ok) {
                        error(diag::tensorError(),
                              "tensor '" + decl.name + "' inline element: " +
                                  r.message,
                              e ? e->span : init.span);
                        continue;
                    }
                    validateInlineElement(r.value, dtype,
                                          "tensor '" + decl.name + "' inline",
                                          e ? e->span : init.span, true);
                }
            }
        } else if (init.kind == TensorInit::Kind::File) {
            std::uint64_t bytes = 0;
            if (elementsKnown && isTensorDeclDtype(dtype)) {
                bytes = dataSizeFor(dtype, elements);
            }
            if (!isTensorDeclDtype(dtype)) bytes = 0;
            validateFileInit(init.args, "tensor '" + decl.name + "'",
                             bytes, "", dtype, nullptr, true);
        } else {
            // zeros/ones are valid for every supported dtype.
        }
    }

    // Optional tensor attribute block (extension-safe, validated if present).
    std::map<std::string, Value> attrs;
    bool trainable = true;
    bool frozen = false;
    for (const Attribute& attr : decl.attributes) {
        if (attrs.count(attr.name)) {
            error(diag::duplicate(),
                  "duplicate attribute '" + attr.name + "' on tensor '" +
                      decl.name + "'",
                  attr.span);
            continue;
        }
        if (!attr.value) continue;
        EvalResult r = evalConstExpr(attr.value);
        if (!r.ok) {
            error(r.code.empty() ? diag::constEval() : r.code,
                  "tensor attribute '" + attr.name + "': " + r.message,
                  attr.span);
            continue;
        }
        if (attr.name == "trainable") {
            if (r.value.kind != Value::Kind::Bool) {
                error(diag::invalidValue(),
                      "tensor attribute 'trainable' must be a boolean",
                      attr.span);
            } else {
                trainable = r.value.boolValue;
            }
        } else if (attr.name == "frozen") {
            if (r.value.kind != Value::Kind::Bool) {
                error(diag::invalidValue(),
                      "tensor attribute 'frozen' must be a boolean",
                      attr.span);
            } else {
                frozen = r.value.boolValue;
            }
        } else {
            error(diag::unknownAttr(),
                  "unknown attribute '" + attr.name + "' on tensor '" +
                      decl.name + "'",
                  attr.span);
            continue;
        }
        attrs[attr.name] = r.value;
    }
    st.quantized = decl.hasQuant;
    st.quantValid = st.quantValid && (!needsQuant || (decl.hasQuant && !quantBad_.count(&decl)));
    if (needsQuant && quantBad_.count(&decl)) st.quantValid = false;
    tensorStates_[&decl] = st;

    TensorInfo info;
    info.name = decl.name;
    info.type = type;
    info.dtype = dtype;
    info.trainable = trainable && !frozen;
    info.frozen = frozen;
    info.init = init.kind == TensorInit::Kind::Zeros ? "zeros"
                : init.kind == TensorInit::Kind::Ones ? "ones"
                : init.kind == TensorInit::Kind::Const ? "const"
                : init.kind == TensorInit::Kind::File ? "file"
                : init.kind == TensorInit::Kind::Inline ? "inline"
                : "error";
    info.quantized = st.quantized;
    info.quantScheme = st.scheme;
    info.quantCount = st.quantCount;
    info.attributes = std::move(attrs);
    info.span = decl.span;
    tensorTypes_[&decl] = info.type;
    if (record) {
        result_.tensors[decl.name] = info;
        Symbol sym;
        sym.name = decl.name;
        sym.kind = SymbolKind::Tensor;
        sym.type = info.type;
        sym.span = decl.span;
        sym.detail = dtype;
        result_.symbols.define(sym);
    }
}


// ---- shared shape / expression helpers ------------------------------------

bool shapesUnify(const ShapeInfo& a, const ShapeInfo& b) {
    if (!a.known || !b.known) return true;
    DimBindings bind;
    ShapeInfo out;
    return bind.unifyShape(a, b, out);
}

bool shapeRankAtLeast(const ShapeInfo& s, int rank) {
    return !s.known || s.isScalar || static_cast<int>(s.dims.size()) >= rank;
}

bool valueAsIntAttr(const std::map<std::string, Value>& attrs,
                    const std::string& name, std::int64_t& out) {
    auto it = attrs.find(name);
    if (it == attrs.end()) return false;
    if (it->second.kind == Value::Kind::Int) {
        out = it->second.intValue;
        return true;
    }
    if (it->second.kind == Value::Kind::Float &&
        std::isfinite(it->second.floatValue) &&
        std::floor(it->second.floatValue) == it->second.floatValue &&
        it->second.floatValue >= -9.2e18 && it->second.floatValue <= 9.2e18) {
        out = static_cast<std::int64_t>(it->second.floatValue);
        return true;
    }
    return false;
}

bool valueAsFloatAttr(const std::map<std::string, Value>& attrs,
                      const std::string& name, double& out) {
    auto it = attrs.find(name);
    if (it == attrs.end()) return false;
    if (it->second.kind == Value::Kind::Float) {
        out = it->second.floatValue;
        return std::isfinite(out);
    }
    if (it->second.kind == Value::Kind::Int) {
        out = static_cast<double>(it->second.intValue);
        return std::isfinite(out);
    }
    return false;
}

bool valueAsBoolAttr(const std::map<std::string, Value>& attrs,
                     const std::string& name, bool& out) {
    auto it = attrs.find(name);
    if (it == attrs.end()) return false;
    if (it->second.kind == Value::Kind::Bool) {
        out = it->second.boolValue;
        return true;
    }
    return false;
}

bool valueAsStringAttr(const std::map<std::string, Value>& attrs,
                       const std::string& name, std::string& out) {
    auto it = attrs.find(name);
    if (it == attrs.end()) return false;
    if (it->second.kind == Value::Kind::String) {
        out = it->second.stringValue;
        return true;
    }
    return false;
}

bool valueAsIntListAttr(const std::map<std::string, Value>& attrs,
                        const std::string& name, std::vector<std::int64_t>& out) {
    auto it = attrs.find(name);
    if (it == attrs.end()) return false;
    if (it->second.kind != Value::Kind::List) return false;
    std::vector<std::int64_t> values;
    for (const Value& item : it->second.list) {
        if (item.kind != Value::Kind::Int) return false;
        values.push_back(item.intValue);
    }
    out = std::move(values);
    return true;
}

bool hasExplicitAttribute(const std::vector<Attribute>& attrs,
                          const std::string& name) {
    for (const Attribute& a : attrs) {
        if (a.name == name) return true;
    }
    return false;
}

void collectExprCallNames(const ExprPtr& expr, std::set<std::string>& out) {
    if (!expr) return;
    if (expr->kind == Expr::Kind::Call) {
        std::string name = expr->name;
        if (name.empty() && expr->base) {
            if (expr->base->kind == Expr::Kind::Ident) name = expr->base->name;
            else if (expr->base->kind == Expr::Kind::Member) name = expr->base->name;
        }
        if (!name.empty()) out.insert(name);
    }
    collectExprCallNames(expr->base, out);
    collectExprCallNames(expr->index, out);
    collectExprCallNames(expr->lhs, out);
    collectExprCallNames(expr->rhs, out);
    collectExprCallNames(expr->third, out);
    for (const ExprPtr& e : expr->elements) collectExprCallNames(e, out);
    for (const CallArg& a : expr->args) collectExprCallNames(a.value, out);
    for (const Attribute& a : expr->attributes) collectExprCallNames(a.value, out);
}

void collectExprTensorRefs(const ExprPtr& expr,
                           std::vector<const Expr*>& out) {
    if (!expr) return;
    if (expr->kind == Expr::Kind::Ident || expr->kind == Expr::Kind::Member) {
        out.push_back(expr.get());
    }
    collectExprTensorRefs(expr->base, out);
    collectExprTensorRefs(expr->index, out);
    collectExprTensorRefs(expr->lhs, out);
    collectExprTensorRefs(expr->rhs, out);
    collectExprTensorRefs(expr->third, out);
    for (const ExprPtr& e : expr->elements) collectExprTensorRefs(e, out);
    for (const CallArg& a : expr->args) collectExprTensorRefs(a.value, out);
    for (const Attribute& a : expr->attributes) collectExprTensorRefs(a.value, out);
}

// ---- model tensors / composite op declaration validation ------------------

void Analyzer::validateTensors(const ModelDecl& model, ModuleEnv* env,
                               bool record) {
    (void)env;
    std::set<std::string> seen;
    if (model.tensors.size() > 1000000) {
        error(diag::limitExceeded(),
              "model '" + model.name + "' declares too many tensors",
              model.span);
    }
    for (const TensorDecl& decl : model.tensors) {
        if (decl.name.empty()) continue;
        std::string previousFile = file_;
        if (!seen.insert(decl.name).second) {
            error(diag::duplicate(),
                  "duplicate tensor declaration '" + decl.name + "' in model '" +
                      model.name + "'",
                  decl.span);
        }
        // Duplicate declarations are still checked for declaration errors,
        // but only the first contributes to the symbol table.
        bool dup = seen.count(decl.name) > 1;
        validateTensor(decl, record && !dup);
        file_ = previousFile;
    }
}

bool Analyzer::bodyCallsName(const OpDecl& op, const std::string& name) const {
    for (const StmtPtr& stmt : op.body) {
        if (!stmt) continue;
        std::set<std::string> names;
        collectExprCallNames(stmt->expr, names);
        if (names.count(name)) return true;
        collectExprCallNames(stmt->value, names);
        if (names.count(name)) return true;
    }
    return false;
}

void Analyzer::validateTopLevelOps(ModuleEnv* env) {
    if (!env || !env->program) return;
    std::map<std::string, const OpDecl*> all;
    for (const OpDecl& op : env->program->ops) all[op.name] = &op;
    for (const OpDecl& op : env->program->ops) {
        opEnv_ = env;
        opModel_ = nullptr;
        bool record = (env == rootEnv_ || env == selectedEnv_);
        validateOp(op, record);
    }
    checkOpRecursionList(env->program->ops, all, env, true);
}

void Analyzer::validateModelOps(const ModelDecl& model, ModuleEnv* env,
                                bool record) {
    std::set<std::string> seen;
    std::set<std::string> tensorNames;
    for (const TensorDecl& t : model.tensors) tensorNames.insert(t.name);
    std::map<std::string, const OpDecl*> all;
    for (const OpDecl& op : model.ops) all[op.name] = &op;
    if (env) {
        if (env->program) {
            for (const OpDecl& op : env->program->ops) {
                if (all.find(op.name) == all.end()) all[op.name] = &op;
            }
        }
        for (const auto& kv : env->importedOps) {
            if (all.find(kv.first) == all.end()) all[kv.first] = kv.second;
        }
    }
    for (const OpDecl& op : model.ops) {
        if (op.name.empty()) continue;
        if (!seen.insert(op.name).second) {
            error(diag::duplicate(),
                  "duplicate composite op '" + op.name + "' in model '" +
                      model.name + "'",
                  op.span);
            continue;
        }
        if (tensorNames.count(op.name)) {
            error(diag::duplicate(),
                  "composite op '" + op.name +
                      "' collides with a tensor of the same name",
                  op.span);
        }
        if (builtinOpRegistry().find(op.name) != builtinOpRegistry().end()) {
            error(diag::duplicate(),
                  "composite op '" + op.name +
                      "' cannot redefine a built-in op name",
                  op.span);
        }
        if (env) {
            if (env->importedOps.find(op.name) != env->importedOps.end()) {
                error(diag::duplicate(),
                      "composite op '" + op.name +
                          "' collides with an imported op",
                      op.span);
            }
            if (env->program) {
                for (const OpDecl& top : env->program->ops) {
                    if (top.name == op.name) {
                        error(diag::duplicate(),
                              "composite op '" + op.name +
                                  "' collides with a top-level op",
                              op.span);
                        break;
                    }
                }
            }
        }
        opEnv_ = env;
        opModel_ = &model;
        validateOp(op, record);
    }
    checkOpRecursionList(model.ops, all, env, false);
}

void Analyzer::validateOp(const OpDecl& op, bool record) {
    std::set<std::string> paramNames;
    std::vector<OpParamInfo> params;
    std::map<std::string, TypeInfo> paramTypes;
    for (const OpParam& p : op.params) {
        if (p.name.empty()) continue;
        if (!paramNames.insert(p.name).second) {
            error(diag::duplicate(),
                  "duplicate parameter '" + p.name + "' in op '" + op.name +
                      "'",
                  p.span);
        }
        TypeInfo pt;
        evalTypeExpr(p.type, "op", pt, true);
        OpParamInfo info;
        info.name = p.name;
        info.type = pt;
        params.push_back(info);
        if (paramTypes.find(p.name) == paramTypes.end()) {
            paramTypes[p.name] = pt;
        }
    }
    TypeInfo ret;
    bool retOk = evalTypeExpr(op.returnType, "op", ret, true);
    (void)retOk;

    Scope scope;
    scope.model = opModel_;
    scope.env = opEnv_;
    scope.opBody = true;
    scope.values = paramTypes;
    if (opModel_) {
        for (const OpDecl& other : opModel_->ops) {
            scope.localOps[other.name] = &other;
        }
    }

    std::size_t returnIndex = static_cast<std::size_t>(-1);
    std::size_t returnCount = 0;
    std::size_t lastIndex = op.body.empty() ? 0 : op.body.size() - 1;
    std::set<std::string> locals;
    for (std::size_t i = 0; i < op.body.size(); ++i) {
        const StmtPtr& stmt = op.body[i];
        if (!stmt) continue;
        if (stmt->kind == Stmt::Kind::Return) {
            ++returnCount;
            if (returnIndex == static_cast<std::size_t>(-1)) returnIndex = i;
        }
    }
    if (returnCount == 0) {
        error(diag::arity(),
              "composite op '" + op.name + "' must end with a return statement",
              op.span);
    } else if (returnCount > 1 || returnIndex != lastIndex) {
        error(diag::arity(),
              "composite op '" + op.name +
                  "' must have exactly one return statement as its final statement",
              op.span);
    }

    for (std::size_t i = 0; i < op.body.size(); ++i) {
        const StmtPtr& stmt = op.body[i];
        if (!stmt) continue;
        switch (stmt->kind) {
            case Stmt::Kind::Let: {
                if (stmt->name.empty()) break;
                if (paramNames.count(stmt->name) || locals.count(stmt->name)) {
                    error(diag::duplicate(),
                          "local '" + stmt->name + "' in op '" + op.name +
                              "' duplicates a parameter or earlier local",
                          stmt->span);
                } else {
                    locals.insert(stmt->name);
                }
                TypeInfo t = inferExprType(stmt->expr, scope, true);
                if (t.kind == TypeInfo::Kind::Error ||
                    t.kind == TypeInfo::Kind::Unknown) {
                    t = TypeInfo::error();
                } else if (t.kind != TypeInfo::Kind::Tensor) {
                    error(diag::typeMismatch(),
                          "local '" + stmt->name + "' in op '" + op.name +
                              "' must be bound to a tensor expression",
                          stmt->span);
                }
                if (paramNames.count(stmt->name) == 0 &&
                    scope.values.find(stmt->name) == scope.values.end()) {
                    scope.values[stmt->name] = t;
                }
                break;
            }
            case Stmt::Kind::Return: {
                TypeInfo t = inferExprType(stmt->expr, scope, true);
                if (t.kind == TypeInfo::Kind::Tensor &&
                    ret.kind == TypeInfo::Kind::Tensor) {
                    if (!t.name.empty() && !ret.name.empty() &&
                        t.name != ret.name) {
                        error(diag::typeMismatch(),
                              "return type of op '" + op.name + "' is " +
                                  ret.toString() + ", found " + t.toString(),
                              stmt->span);
                    } else if (t.shape.known && ret.shape.known &&
                               !shapesUnify(ret.shape, t.shape)) {
                        error(diag::shapeMismatch(),
                              "return shape of op '" + op.name +
                                  "' is " + ret.shape.toString() + ", found " +
                                  t.shape.toString(),
                              stmt->span);
                    }
                } else if (t.kind != TypeInfo::Kind::Error &&
                           t.kind != TypeInfo::Kind::Unknown) {
                    error(diag::typeMismatch(),
                          "return expression of op '" + op.name +
                              "' must be tensor-valued",
                          stmt->span);
                }
                break;
            }
            case Stmt::Kind::ExprStmt:
                error(diag::unknownOp(),
                      "expressions are not valid statements in op '" + op.name +
                          "'; use 'let' or 'return'",
                      stmt->span);
                break;
            case Stmt::Kind::Error:
                break;
        }
        (void)ret;
    }

    if (record && !op.name.empty() &&
        builtinOpRegistry().find(op.name) == builtinOpRegistry().end()) {
        OpSignature sig;
        sig.name = op.name;
        sig.params = std::move(params);
        sig.minArgs = static_cast<int>(op.params.size());
        sig.maxArgs = static_cast<int>(op.params.size());
        sig.variadic = false;
        sig.returnType = ret;
        sig.builtin = false;
        sig.opCode = 0;
        sig.outputCount = 1;
        sig.shapeRule = ShapeRule::Unknown;
        sig.span = op.span;
        result_.ops[op.name] = std::move(sig);
    }
}

void Analyzer::checkOpRecursion(const ModelDecl& model, ModuleEnv* env) {
    std::map<std::string, const OpDecl*> all;
    for (const OpDecl& op : model.ops) all[op.name] = &op;
    if (env && env->program) {
        for (const OpDecl& op : env->program->ops) {
            if (all.find(op.name) == all.end()) all[op.name] = &op;
        }
    }
    if (env) {
        for (const auto& kv : env->importedOps) {
            if (all.find(kv.first) == all.end()) all[kv.first] = kv.second;
        }
    }
    checkOpRecursionList(model.ops, all, env, false);
}

void Analyzer::checkOpRecursionList(const std::vector<OpDecl>& ops,
                                    std::map<std::string, const OpDecl*>& all,
                                    ModuleEnv* env, bool topLevel) {
    (void)env;
    (void)topLevel;
    std::set<std::string> localNames;
    for (const OpDecl& op : ops) localNames.insert(op.name);
    std::map<std::string, std::set<std::string>> calls;
    for (const OpDecl& op : ops) {
        std::set<std::string> names;
        for (const StmtPtr& stmt : op.body) {
            if (!stmt) continue;
            collectExprCallNames(stmt->expr, names);
            collectExprCallNames(stmt->value, names);
        }
        calls[op.name] = std::move(names);
    }
    std::map<std::string, int> color;
    std::vector<std::string> stack;
    bool reported = false;
    std::string reportedOwner;
    std::function<void(const std::string&)> dfs =
        [&](const std::string& name) {
            color[name] = 1;
            stack.push_back(name);
            for (const std::string& callee : calls[name]) {
                if (localNames.find(callee) == localNames.end()) continue;
                if (color[callee] == 1) {
                    if (!reported) {
                        reported = true;
                        reportedOwner = name;
                        const OpDecl* owner =
                            all.count(name) ? all[name] : nullptr;
                        Span span = owner ? owner->span : Span{};
                        error(diag::cycle(),
                              "composite op '" + name +
                                  "' is recursive (directly or indirectly calls '" +
                                  callee + "')",
                              span);
                    }
                } else if (color[callee] == 0) {
                    dfs(callee);
                }
            }
            stack.pop_back();
            color[name] = 2;
        };
    for (const OpDecl& op : ops) {
        if (color[op.name] == 0) dfs(op.name);
    }
    (void)reportedOwner;
}



// ---- expression / call type inference -------------------------------------

TypeInfo Analyzer::inferExprType(const ExprPtr& expr, Scope& scope, bool report) {
    if (!expr) return TypeInfo::error();
    if (expr->kind == Expr::Kind::Error) return TypeInfo::error();
    const Span& span = expr->span;
    switch (expr->kind) {
        case Expr::Kind::Error:
            return TypeInfo::error();
        case Expr::Kind::IntLit:
            return TypeInfo::primitive(TypeInfo::Kind::Int);
        case Expr::Kind::FloatLit:
            return TypeInfo::primitive(TypeInfo::Kind::Float);
        case Expr::Kind::BoolLit:
            return TypeInfo::primitive(TypeInfo::Kind::Bool);
        case Expr::Kind::StringLit:
            return TypeInfo::primitive(TypeInfo::Kind::String);
        case Expr::Kind::NullLit:
            return TypeInfo::primitive(TypeInfo::Kind::Null);
        case Expr::Kind::Wildcard:
            if (report) {
                error(diag::typeMismatch(),
                      "'?' is only valid in type expressions, not as a value",
                      span);
            }
            return TypeInfo::error();
        case Expr::Kind::Ident: {
            auto vit = scope.values.find(expr->name);
            if (vit != scope.values.end()) return vit->second;
            if (scope.graphContext) {
                if (scope.futureNodes &&
                    scope.futureNodes->count(expr->name)) {
                    if (report) {
                        error(diag::unresolved(),
                              "value '" + expr->name +
                                  "' is used before it is defined",
                              span,
                              "a node may only reference graph inputs, earlier node outputs, or tensors");
                    }
                    if (scope.deps && scope.producers &&
                        !scope.nodeName.empty()) {
                        auto pit = scope.producers->find(expr->name);
                        if (pit != scope.producers->end()) {
                            scope.deps->operator[](scope.nodeName).insert(
                                pit->second);
                        } else {
                            scope.deps->operator[](scope.nodeName).insert(
                                expr->name);
                        }
                    }
                    return TypeInfo::error();
                }
                const TensorDecl* td = findTensorByIdent(expr->name, scope);
                if (td) {
                    scope.tensorUses.insert(td->name);
                    auto tit = tensorTypes_.find(td);
                    if (tit != tensorTypes_.end()) return tit->second;
                    return tensorSignature(*td, scope.env);
                }
                if (report) {
                    error(diag::unresolved(),
                          "unresolved value or tensor name '" + expr->name +
                              "'",
                          span);
                }
                return TypeInfo::error();
            }
            if (report) {
                error(diag::unresolved(),
                      "unresolved name '" + expr->name + "'", span);
            }
            return TypeInfo::error();
        }
        case Expr::Kind::Member: {
            const TensorDecl* td = resolveTensorName(*expr, scope, report);
            if (!td) return TypeInfo::error();
            scope.tensorUses.insert(td->name);
            auto tit = tensorTypes_.find(td);
            if (tit != tensorTypes_.end()) return tit->second;
            return tensorSignature(*td, scope.env);
        }
        case Expr::Kind::Call: {
            CallInfo info = checkCallExpr(*expr, scope, report);
            if (!info.outputs.empty()) return info.outputs.front();
            return TypeInfo::error();
        }
        case Expr::Kind::Unary: {
            TypeInfo t = inferExprType(expr->lhs, scope, report);
            if (t.kind == TypeInfo::Kind::Error ||
                t.kind == TypeInfo::Kind::Unknown) {
                return TypeInfo::error();
            }
            if (expr->unaryOp == UnaryOp::Not) {
                if (t.kind != TypeInfo::Kind::Bool) {
                    if (report) {
                        error(diag::typeMismatch(),
                              "'!' requires a boolean operand", span);
                    }
                    return TypeInfo::error();
                }
                return TypeInfo::primitive(TypeInfo::Kind::Bool);
            }
            if (t.kind != TypeInfo::Kind::Int &&
                t.kind != TypeInfo::Kind::Float) {
                if (report) {
                    error(diag::typeMismatch(),
                          "unary sign requires a numeric operand", span);
                }
                return TypeInfo::error();
            }
            return t;
        }
        case Expr::Kind::Binary: {
            TypeInfo l = inferExprType(expr->lhs, scope, report);
            TypeInfo r = inferExprType(expr->rhs, scope, report);
            if (l.kind == TypeInfo::Kind::Error ||
                r.kind == TypeInfo::Kind::Error) {
                return TypeInfo::error();
            }
            auto scalarNumeric = [](const TypeInfo& t) {
                return t.kind == TypeInfo::Kind::Int ||
                       t.kind == TypeInfo::Kind::Float;
            };
            switch (expr->binaryOp) {
                case BinaryOp::Add:
                case BinaryOp::Sub:
                case BinaryOp::Mul:
                case BinaryOp::Div:
                case BinaryOp::Mod: {
                    if (!scalarNumeric(l) || !scalarNumeric(r)) {
                        if (report) {
                            error(diag::typeMismatch(),
                                  "operator '" +
                                      std::string(binaryOpName(expr->binaryOp)) +
                                      "' requires scalar numeric operands",
                                  span);
                        }
                        return TypeInfo::error();
                    }
                    if (l.kind != r.kind) {
                        if (report) {
                            error(diag::typeMismatch(),
                                  "operator '" +
                                      std::string(binaryOpName(expr->binaryOp)) +
                                      "' requires matching operand types",
                                  span);
                        }
                        return TypeInfo::error();
                    }
                    if (expr->binaryOp == BinaryOp::Mod &&
                        l.kind != TypeInfo::Kind::Int) {
                        if (report) {
                            error(diag::typeMismatch(),
                                  "'%' requires integer operands", span);
                        }
                        return TypeInfo::error();
                    }
                    return l;
                }
                case BinaryOp::Eq:
                case BinaryOp::NotEq: {
                    bool ok = (l.kind == r.kind &&
                               (scalarNumeric(l) ||
                                l.kind == TypeInfo::Kind::Bool ||
                                l.kind == TypeInfo::Kind::String ||
                                l.kind == TypeInfo::Kind::Null));
                    if (!ok) {
                        if (report) {
                            error(diag::typeMismatch(),
                                  "equality requires matching scalar operands",
                                  span);
                        }
                        return TypeInfo::error();
                    }
                    return TypeInfo::primitive(TypeInfo::Kind::Bool);
                }
                case BinaryOp::Less:
                case BinaryOp::LessEq:
                case BinaryOp::Greater:
                case BinaryOp::GreaterEq: {
                    if (!scalarNumeric(l) || l.kind != r.kind) {
                        if (report) {
                            error(diag::typeMismatch(),
                                  "relational operator requires matching numeric operands",
                                  span);
                        }
                        return TypeInfo::error();
                    }
                    return TypeInfo::primitive(TypeInfo::Kind::Bool);
                }
                case BinaryOp::And:
                case BinaryOp::Or: {
                    if (l.kind != TypeInfo::Kind::Bool ||
                        r.kind != TypeInfo::Kind::Bool) {
                        if (report) {
                            error(diag::typeMismatch(),
                                  "logical operator requires boolean operands",
                                  span);
                        }
                        return TypeInfo::error();
                    }
                    return TypeInfo::primitive(TypeInfo::Kind::Bool);
                }
            }
            return TypeInfo::error();
        }
        case Expr::Kind::Conditional: {
            TypeInfo c = inferExprType(expr->lhs, scope, report);
            TypeInfo t = inferExprType(expr->rhs, scope, report);
            TypeInfo f = inferExprType(expr->third, scope, report);
            if (c.kind == TypeInfo::Kind::Error ||
                t.kind == TypeInfo::Kind::Error ||
                f.kind == TypeInfo::Kind::Error) {
                return TypeInfo::error();
            }
            if (c.kind != TypeInfo::Kind::Bool) {
                if (report) {
                    error(diag::typeMismatch(),
                          "conditional condition must be boolean", span);
                }
                return TypeInfo::error();
            }
            if (t.kind != f.kind) {
                if (report) {
                    error(diag::typeMismatch(),
                          "conditional branches must have the same type", span);
                }
                return TypeInfo::error();
            }
            return t;
        }
        case Expr::Kind::List: {
            TypeInfo elem = TypeInfo::unknown();
            bool first = true;
            for (const ExprPtr& item : expr->elements) {
                TypeInfo it = inferExprType(item, scope, report);
                if (first) {
                    elem = it;
                    first = false;
                } else if (it.kind != TypeInfo::Kind::Error &&
                           elem.kind != TypeInfo::Kind::Error &&
                           it.kind != elem.kind) {
                    if (report) {
                        error(diag::typeMismatch(),
                              "array elements must have the same type", span);
                    }
                    elem = TypeInfo::unknown();
                }
            }
            return TypeInfo::list(elem);
        }
        case Expr::Kind::Tuple: {
            std::vector<TypeInfo> elems;
            for (const ExprPtr& item : expr->elements) {
                elems.push_back(inferExprType(item, scope, report));
            }
            return TypeInfo::tuple(std::move(elems));
        }
        case Expr::Kind::Shape:
            return TypeInfo::shapeType();
        case Expr::Kind::Index:
            if (report) {
                error(diag::typeMismatch(),
                      "indexing is not supported in v2.0 expressions", span);
            }
            return TypeInfo::error();
    }
    return TypeInfo::error();
}

Analyzer::CallInfo Analyzer::checkCallExpr(const Expr& expr, Scope& scope,
                                           bool report) {
    CallInfo info;
    if (expr.kind != Expr::Kind::Call) {
        if (report) {
            error(diag::unknownOp(), "expression is not an op call", expr.span);
        }
        return info;
    }
    if (!expr.base) {
        if (report) error(diag::unknownOp(), "missing op callee", expr.span);
        return info;
    }
    bool qualified = false;
    std::string alias;
    std::string name = calleeName(*expr.base, qualified, alias);
    if (name.empty()) {
        if (report) {
            error(diag::unknownOp(), "invalid op callee expression", expr.span);
        }
        return info;
    }
    info.name = name;

    const OpSignature* sig = nullptr;
    auto bit = builtinOpRegistry().find(name);
    if (bit != builtinOpRegistry().end()) {
        if (!isCallableBuiltin(bit->second)) {
            if (report) {
                error(diag::unknownOp(),
                      "built-in op '" + name +
                          "' is generated by declarations and is not callable",
                      expr.span);
            }
            return info;
        }
        if (qualified) {
            if (report) {
                error(diag::unresolved(),
                      "built-in op '" + name + "' cannot be qualified with '" +
                          alias + "'",
                      expr.span);
            }
            return info;
        }
        sig = &bit->second;
    }

    std::vector<TypeInfo> argTypes;
    std::vector<Span> argSpans;
    for (const CallArg& arg : expr.args) {
        Span sp = arg.value ? arg.value->span : arg.span;
        argSpans.push_back(sp);
        argTypes.push_back(inferExprType(arg.value, scope, report));
    }

    if (sig) {
        auto& attrs = info.attrs;
        validateAttributes(*sig, expr.attributes, name, attrs, report);
        int count = static_cast<int>(argTypes.size());
        bool arityOk = true;
        bool hasBiasExplicit = hasExplicitAttribute(expr.attributes, "has_bias");
        if (name == "linear") {
            if (count == 2) {
                bool hb = true;
                if (hasBiasExplicit && valueAsBoolAttr(attrs, "has_bias", hb) &&
                    hb) {
                    if (report) {
                        error(diag::arity(),
                              "linear with 2 arguments requires has_bias = false",
                              expr.span);
                    }
                    arityOk = false;
                }
                attrs["has_bias"] = Value::makeBool(false);
            } else if (count == 3) {
                bool hb = true;
                if (hasBiasExplicit && valueAsBoolAttr(attrs, "has_bias", hb) &&
                    !hb) {
                    if (report) {
                        error(diag::arity(),
                              "linear with 3 arguments conflicts with has_bias = false",
                              expr.span);
                    }
                    arityOk = false;
                }
                attrs["has_bias"] = Value::makeBool(true);
            } else {
                if (report) {
                    error(diag::arity(),
                          "linear expects 2 or 3 arguments, found " +
                              std::to_string(count),
                          expr.span);
                }
                arityOk = false;
            }
        } else if (name == "concat") {
            if (count < 2) {
                if (report) {
                    error(diag::arity(),
                          "concat expects at least 2 arguments, found " +
                              std::to_string(count),
                          expr.span);
                }
                arityOk = false;
            }
        } else if (count < sig->minArgs ||
                   (sig->maxArgs >= 0 && count > sig->maxArgs)) {
            std::string expected;
            if (sig->maxArgs >= 0 && sig->minArgs == sig->maxArgs) {
                expected = std::to_string(sig->minArgs);
            } else if (sig->maxArgs >= 0) {
                expected = std::to_string(sig->minArgs) + ".." +
                           std::to_string(sig->maxArgs);
            } else {
                expected = "at least " + std::to_string(sig->minArgs);
            }
            if (report) {
                error(diag::arity(),
                      "op '" + name + "' expects " + expected +
                          " argument(s), found " + std::to_string(count),
                      expr.span);
            }
            arityOk = false;
        }
        info.builtin = true;
        if (arityOk) {
            bool ok = inferBuiltin(*sig, expr, argTypes, argSpans, attrs,
                                   scope, info.outputs, report);
            info.valid = ok;
        } else {
            info.outputs.assign(
                static_cast<std::size_t>(sig->outputCount),
                TypeInfo::error());
            info.valid = false;
        }
        return info;
    }

    const OpDecl* decl = findCompositeOp(*expr.base, scope, report);
    if (!decl) return info;
    info.composite = true;
    info.compositeDecl = decl;
    info.name = decl->name;
    if (!expr.attributes.empty()) {
        if (report) {
            error(diag::unknownAttr(),
                  "attribute blocks are not allowed on composite op call '" +
                      decl->name + "'",
                  expr.attributes.front().span,
                  "composite ops are expanded before primitive attributes are applied");
        }
    }
    if (argTypes.size() != decl->params.size()) {
        if (report) {
            error(diag::arity(),
                  "composite op '" + decl->name + "' expects " +
                      std::to_string(decl->params.size()) +
                      " argument(s), found " +
                      std::to_string(argTypes.size()),
                  expr.span);
        }
        info.outputs.push_back(TypeInfo::error());
        info.valid = false;
        return info;
    }
    DimBindings bind;
    bool ok = true;
    for (std::size_t i = 0; i < decl->params.size(); ++i) {
        TypeInfo expected;
        evalTypeExpr(decl->params[i].type, "op", expected, false);
        const TypeInfo& actual = argTypes[i];
        Span sp = i < argSpans.size() ? argSpans[i] : expr.span;
        if (actual.kind == TypeInfo::Kind::Error ||
            actual.kind == TypeInfo::Kind::Unknown) {
            continue;
        }
        if (expected.kind != TypeInfo::Kind::Tensor) continue;
        if (actual.kind != TypeInfo::Kind::Tensor) {
            if (report) {
                error(diag::typeMismatch(),
                      "argument " + std::to_string(i + 1) + " ('" +
                          decl->params[i].name + "') of composite op '" +
                          decl->name + "' must be a tensor",
                      sp);
            }
            ok = false;
            continue;
        }
        if (!expected.name.empty() && !actual.name.empty() &&
            expected.name != actual.name) {
            if (report) {
                error(diag::typeMismatch(),
                      "argument " + std::to_string(i + 1) + " ('" +
                          decl->params[i].name + "') of composite op '" +
                          decl->name + "' has dtype " + actual.name +
                          ", expected " + expected.name,
                      sp);
            }
            ok = false;
        }
        if (expected.shape.known && actual.shape.known) {
            ShapeInfo out;
            if (!bind.unifyShape(expected.shape, actual.shape, out)) {
                if (report) {
                    error(diag::shapeMismatch(),
                          "shape of argument " + std::to_string(i + 1) +
                              " ('" + decl->params[i].name +
                              "') does not match composite op '" + decl->name +
                              "'",
                          sp);
                }
                ok = false;
            }
        }
    }
    TypeInfo ret;
    evalTypeExpr(decl->returnType, "op", ret, false);
    if (ret.kind == TypeInfo::Kind::Tensor && ret.shape.known) {
        ret.shape = bind.resolveShape(ret.shape);
    }
    if (ret.kind != TypeInfo::Kind::Tensor) ret = TypeInfo::error();
    info.outputs.push_back(ret);
    info.valid = ok;
    return info;
}

bool Analyzer::inferBuiltin(const OpSignature& sig, const Expr& callExpr,
                            const std::vector<TypeInfo>& args,
                            const std::vector<Span>& argSpans,
                            std::map<std::string, Value>& attrs, Scope& scope,
                            std::vector<TypeInfo>& outputs, bool report) {
    const std::string& name = sig.name;
    (void)callExpr;
    auto spanAt = [&](std::size_t i) -> Span {
        if (i < argSpans.size()) return argSpans[i];
        return callExpr.span;
    };
    auto paramNameAt = [&](std::size_t i) -> std::string {
        if (sig.params.empty()) return "arg";
        if (i < sig.params.size()) return sig.params[i].name;
        return sig.params.back().name;
    };
    bool ok = true;
    auto fail = [&](const std::string& code, const std::string& msg,
                    const Span& sp) {
        if (report) error(code, msg, sp);
        ok = false;
    };
    for (std::size_t i = 0; i < args.size(); ++i) {
        std::string pname = paramNameAt(i);
        if (!requireTensorArg(name, i + 1, pname, args[i], spanAt(i), report)) {
            ok = false;
        }
    }
    // Record trainable parameter candidates referenced by weight slots.
    if (scope.graphContext) {
        auto markParam = [&](std::size_t idx) {
            if (idx >= callExpr.args.size() || !callExpr.args[idx].value) return;
            const TensorDecl* td =
                resolveTensorName(*callExpr.args[idx].value, scope, false);
            if (td && isFloatDtype(td->type.dtype)) {
                scope.trainableTensors.insert(td->name);
            }
        };
        if (name == "linear") {
            markParam(1);
            markParam(2);
        } else if (name == "embedding") {
            markParam(1);
        } else if (name == "layernorm") {
            markParam(1);
            markParam(2);
        } else if (name == "rmsnorm") {
            markParam(1);
        }
    }

    auto argShape = [&](std::size_t i) -> const ShapeInfo& {
        static ShapeInfo unknown;
        if (i >= args.size() || args[i].kind != TypeInfo::Kind::Tensor) {
            return unknown;
        }
        return args[i].shape;
    };
    auto argDtype = [&](std::size_t i) -> std::string {
        if (i >= args.size() || args[i].kind != TypeInfo::Kind::Tensor) {
            return std::string();
        }
        return args[i].name;
    };
    auto requireFloatSlot = [&](std::size_t i, const std::string& what) {
        if (i >= args.size()) return;
        if (args[i].kind != TypeInfo::Kind::Tensor) return;
        if (args[i].name.empty()) return;
        if (!isFloatOrQuantDtype(args[i].name)) {
            fail(diag::shapeMismatch(),
                 "argument '" + what + "' of op '" + name +
                     "' must have a float or quantized dtype, found " +
                     args[i].name,
                 spanAt(i));
        }
    };
    auto requireFloatOnly = [&](std::size_t i, const std::string& what) {
        if (i >= args.size()) return;
        if (args[i].kind != TypeInfo::Kind::Tensor) return;
        if (args[i].name.empty()) return;
        if (!isFloatDtype(args[i].name)) {
            fail(diag::shapeMismatch(),
                 "argument '" + what + "' of op '" + name +
                     "' must have a float dtype, found " + args[i].name,
                 spanAt(i));
        }
    };
    auto requireIntOnly = [&](std::size_t i, const std::string& what) {
        if (i >= args.size()) return;
        if (args[i].kind != TypeInfo::Kind::Tensor) return;
        if (args[i].name.empty()) return;
        if (args[i].name != "i32" && args[i].name != "i8" &&
            args[i].name != "i4") {
            fail(diag::shapeMismatch(),
                 "argument '" + what + "' of op '" + name +
                     "' must have an integer dtype, found " + args[i].name,
                 spanAt(i));
        }
    };

    auto makeOutput = [&](const ShapeInfo& shape, const std::string& dtype)
        -> TypeInfo {
        return TypeInfo::tensor(shape, dtype.empty() ? args.empty()
                                                           ? std::string()
                                                           : argDtype(0)
                                                     : dtype);
    };

    // Helper for binary broadcast.
    auto broadcast = [&](const ShapeInfo& a, const ShapeInfo& b,
                         ShapeInfo& out) -> bool {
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
        out.known = true;
        out.isScalar = false;
        out.dims.resize(rank);
        for (std::size_t i = 0; i < rank; ++i) {
            bool hasA = i < rank - a.dims.size() ||
                        i >= rank - b.dims.size() ? true : true;
            (void)hasA;
            std::size_t ia = i - (rank - a.dims.size());
            std::size_t ib = i - (rank - b.dims.size());
            bool inA = i >= rank - a.dims.size();
            bool inB = i >= rank - b.dims.size();
            if (!inA) {
                out.dims[i] = b.dims[ib];
                continue;
            }
            if (!inB) {
                out.dims[i] = a.dims[ia];
                continue;
            }
            const Dim& da = a.dims[ia];
            const Dim& db = b.dims[ib];
            if (da.kind == Dim::Kind::Unknown || da.kind == Dim::Kind::Literal) {
                if (da.kind == Dim::Kind::Literal &&
                    (da.value == 1 || da.value == 0)) {
                    out.dims[i] = db;
                    continue;
                }
            }
            if (db.kind == Dim::Kind::Literal &&
                (db.value == 1 || db.value == 0)) {
                out.dims[i] = da;
                continue;
            }
            if (da.kind == Dim::Kind::Literal && db.kind == Dim::Kind::Literal) {
                if (da.value != db.value) return false;
                out.dims[i] = da;
            } else if (da.kind == Dim::Kind::Symbol &&
                       db.kind == Dim::Kind::Symbol) {
                if (da.symbol != db.symbol) {
                    // Keep the first symbolic dimension; runtime unifies.
                    out.dims[i] = da;
                } else {
                    out.dims[i] = da;
                }
            } else if (da.kind == Dim::Kind::Unknown) {
                out.dims[i] = db;
            } else if (db.kind == Dim::Kind::Unknown) {
                out.dims[i] = da;
            } else {
                out.dims[i] = da;
            }
        }
        return true;
    };

    auto scalarOutput = [&](const std::string& dtype) -> TypeInfo {
        return TypeInfo::tensor(ShapeInfo::scalar(), dtype);
    };

    auto opCode = sig.opCode;
    switch (opCode) {
        case 4: { // matmul
            bool ta = false, tb = false;
            valueAsBoolAttr(attrs, "transpose_a", ta);
            valueAsBoolAttr(attrs, "transpose_b", tb);
            requireFloatSlot(0, "a");
            requireFloatSlot(1, "b");
            ShapeInfo a = argShape(0), b = argShape(1);
            if (ta && a.known && a.rank() >= 2) {
                std::swap(a.dims[a.dims.size() - 2], a.dims.back());
            }
            if (tb && b.known && b.rank() >= 2) {
                std::swap(b.dims[b.dims.size() - 2], b.dims.back());
            }
            if (a.known && (a.isScalar || a.rank() < 2)) {
                fail(diag::invalidShape(),
                     "matmul input 'a' must have rank >= 2", spanAt(0));
            }
            if (b.known && (b.isScalar || b.rank() < 2)) {
                fail(diag::invalidShape(),
                     "matmul input 'b' must have rank >= 2", spanAt(1));
            }
            if (a.known && b.known && !a.isScalar && !b.isScalar &&
                a.rank() >= 2 && b.rank() >= 2) {
                if (a.rank() != b.rank()) {
                    fail(diag::shapeMismatch(),
                         "matmul operands must have the same rank", callExpr.span);
                } else {
                    Dim innerA = a.dims[a.dims.size() - 1];
                    Dim innerB = b.dims[b.dims.size() - 2];
                    if (innerA.kind == Dim::Kind::Literal &&
                        innerB.kind == Dim::Kind::Literal &&
                        innerA.value != 0 && innerB.value != 0 &&
                        innerA.value != innerB.value) {
                        fail(diag::shapeMismatch(),
                             "matmul inner dimensions do not match: " +
                                 innerA.toString() + " vs " +
                                 innerB.toString(),
                             callExpr.span);
                    }
                }
            }
            ShapeInfo out;
            if (a.known && b.known && !a.isScalar && !b.isScalar &&
                a.rank() >= 2 && b.rank() == a.rank()) {
                out.known = true;
                out.isScalar = false;
                out.dims.assign(a.dims.begin(), a.dims.end() - 1);
                out.dims.push_back(b.dims.back());
            }
            outputs.push_back(makeOutput(out, ""));
            break;
        }
        case 5: { // linear
            requireFloatSlot(0, "x");
            requireFloatSlot(1, "weight");
            if (args.size() > 2) requireFloatSlot(2, "bias");
            ShapeInfo x = argShape(0), w = argShape(1);
            if (w.known && (w.isScalar || w.rank() != 2)) {
                fail(diag::invalidShape(),
                     "linear weight must have rank 2 [out, in]", spanAt(1));
            }
            if (x.known && (x.isScalar || x.rank() < 1)) {
                fail(diag::invalidShape(),
                     "linear input x must have rank >= 1", spanAt(0));
            }
            if (x.known && w.known && !x.isScalar && !w.isScalar &&
                x.rank() >= 1 && w.rank() == 2) {
                Dim xin = x.dims.back();
                Dim win = w.dims[1];
                if (xin.kind == Dim::Kind::Literal &&
                    win.kind == Dim::Kind::Literal && xin.value != 0 &&
                    win.value != 0 && xin.value != win.value) {
                    fail(diag::shapeMismatch(),
                         "linear input last dimension " + xin.toString() +
                             " does not match weight in-dimension " +
                             win.toString(),
                         callExpr.span);
                }
            }
            if (args.size() > 2) {
                ShapeInfo bs = argShape(2);
                if (bs.known && (bs.isScalar || bs.rank() != 1)) {
                    fail(diag::invalidShape(),
                         "linear bias must have rank 1 [out]", spanAt(2));
                } else if (bs.known && w.known && !w.isScalar &&
                           w.rank() == 2) {
                    Dim bd = bs.dims[0];
                    Dim od = w.dims[0];
                    if (bd.kind == Dim::Kind::Literal &&
                        od.kind == Dim::Kind::Literal && bd.value != 0 &&
                        od.value != 0 && bd.value != od.value) {
                        fail(diag::shapeMismatch(),
                             "linear bias length does not match output features",
                             spanAt(2));
                    }
                }
            }
            ShapeInfo out;
            if (x.known && !x.isScalar && x.rank() >= 1 && w.known &&
                !w.isScalar && w.rank() == 2) {
                out = x;
                out.dims.back() = w.dims[0];
            } else if (x.known) {
                out = x;
                if (out.known && !out.isScalar && out.rank() >= 1) {
                    out.dims.back() = Dim::unknown();
                }
            }
            outputs.push_back(makeOutput(out, argDtype(0)));
            break;
        }
        case 6: { // embedding
            std::int64_t vocab = 0, dim = 0, padding = -1;
            bool hasVocab = valueAsIntAttr(attrs, "vocab_size", vocab);
            bool hasDim = valueAsIntAttr(attrs, "dim", dim);
            valueAsIntAttr(attrs, "padding_idx", padding);
            if (!hasVocab || vocab <= 0) {
                if (hasVocab) {
                    fail(diag::invalidValue(),
                         "embedding vocab_size must be > 0", callExpr.span);
                }
            }
            if (!hasDim || dim <= 0) {
                if (hasDim) {
                    fail(diag::invalidValue(),
                         "embedding dim must be > 0", callExpr.span);
                }
            }
            if (padding < -1 || (hasVocab && padding >= vocab)) {
                fail(diag::invalidValue(),
                     "embedding padding_idx must be -1 or in [0, vocab_size)",
                     callExpr.span);
            }
            requireIntOnly(0, "indices");
            requireFloatSlot(1, "table");
            ShapeInfo table = argShape(1);
            if (table.known && (table.isScalar || table.rank() != 2)) {
                fail(diag::invalidShape(),
                     "embedding table must have rank 2 [vocab_size, dim]",
                     spanAt(1));
            } else if (table.known && hasVocab && hasDim) {
                Dim tv = table.dims[0], td = table.dims[1];
                if (tv.kind == Dim::Kind::Literal && tv.value != 0 &&
                    tv.value != vocab) {
                    fail(diag::shapeMismatch(),
                         "embedding table vocab dimension does not match attribute vocab_size",
                         spanAt(1));
                }
                if (td.kind == Dim::Kind::Literal && td.value != 0 &&
                    td.value != dim) {
                    fail(diag::shapeMismatch(),
                         "embedding table embedding dimension does not match attribute dim",
                         spanAt(1));
                }
            }
            ShapeInfo a = argShape(0), out;
            if (a.known) {
                out = a;
                if (!out.isScalar) {
                    out.dims.push_back(Dim::literal(dim > 0 ? dim : 0));
                }
            }
            outputs.push_back(makeOutput(out, argDtype(1)));
            break;
        }
        case 7:
        case 8: { // layernorm / rmsnorm
            bool isLayer = opCode == 7;
            requireFloatSlot(0, "x");
            if (isLayer) {
                requireFloatSlot(1, "gamma");
                requireFloatSlot(2, "beta");
            } else {
                requireFloatSlot(1, "weight");
            }
            ShapeInfo x = argShape(0);
            if (x.known && (x.isScalar || x.rank() < 1)) {
                fail(diag::invalidShape(),
                     name + " input x must have rank >= 1", spanAt(0));
            }
            std::int64_t axis = -1;
            valueAsIntAttr(attrs, "axis", axis);
            double eps = 1e-5;
            valueAsFloatAttr(attrs, "eps", eps);
            if (!(eps > 0.0) || !std::isfinite(eps)) {
                fail(diag::invalidValue(),
                     name + " eps must be finite and > 0", callExpr.span);
            }
            if (x.known && !x.isScalar && x.rank() >= 1) {
                int normAxis = 0;
                normalizeAxis(axis, x.rank(), normAxis, name, callExpr.span,
                              report);
            }
            auto checkNormParam = [&](std::size_t idx,
                                      const std::string& what) {
                ShapeInfo p = argShape(idx);
                if (!p.known) return;
                if (p.isScalar || p.rank() != 1) {
                    fail(diag::invalidShape(),
                         name + " " + what + " must have rank 1", spanAt(idx));
                    return;
                }
                if (x.known && !x.isScalar && x.rank() >= 1) {
                    int normAxis = 0;
                    if (axis >= -x.rank() && axis < x.rank()) {
                        std::int64_t a = axis < 0 ? axis + x.rank() : axis;
                        normalizeAxis(axis, x.rank(), normAxis, name,
                                      callExpr.span, false);
                        Dim xd = x.dims[static_cast<std::size_t>(normAxis)];
                        Dim pd = p.dims[0];
                        if (xd.kind == Dim::Kind::Literal &&
                            pd.kind == Dim::Kind::Literal && xd.value != 0 &&
                            pd.value != 0 && xd.value != pd.value) {
                            fail(diag::shapeMismatch(),
                                 name + " " + what +
                                     " length does not match normalized dimension",
                                 spanAt(idx));
                        }
                        (void)a;
                    }
                }
            };
            if (isLayer) {
                checkNormParam(1, "gamma");
                checkNormParam(2, "beta");
            } else {
                checkNormParam(1, "weight");
            }
            outputs.push_back(makeOutput(argShape(0), argDtype(0)));
            break;
        }
        case 9:
        case 10:
        case 11: { // relu / gelu / silu
            requireFloatSlot(0, "x");
            outputs.push_back(makeOutput(argShape(0), argDtype(0)));
            break;
        }
        case 12: { // softmax
            requireFloatSlot(0, "x");
            ShapeInfo x = argShape(0);
            std::int64_t axis = -1;
            valueAsIntAttr(attrs, "axis", axis);
            if (x.known && !x.isScalar && x.rank() >= 1) {
                int normAxis = 0;
                normalizeAxis(axis, x.rank(), normAxis, name, callExpr.span,
                              report);
            }
            outputs.push_back(makeOutput(x, argDtype(0)));
            break;
        }
        case 13: { // attention
            std::int64_t numHeads = 0, numKvHeads = 0, headDim = 0;
            bool hasHeads = valueAsIntAttr(attrs, "num_heads", numHeads);
            bool hasHeadDim = valueAsIntAttr(attrs, "head_dim", headDim);
            valueAsIntAttr(attrs, "num_kv_heads", numKvHeads);
            double scale = 0.0;
            valueAsFloatAttr(attrs, "scale", scale);
            if (!hasHeads || numHeads <= 0) {
                if (hasHeads) {
                    fail(diag::invalidValue(),
                         "attention num_heads must be > 0", callExpr.span);
                }
            }
            if (!hasHeadDim || headDim <= 0) {
                if (hasHeadDim) {
                    fail(diag::invalidValue(),
                         "attention head_dim must be > 0", callExpr.span);
                }
            }
            if (numKvHeads != 0) {
                if (numKvHeads < 0 || numKvHeads > numHeads ||
                    (hasHeads && numHeads > 0 &&
                     numHeads % numKvHeads != 0)) {
                    fail(diag::invalidValue(),
                         "attention num_kv_heads must be 0 or a positive divisor of num_heads",
                         callExpr.span);
                }
            }
            if (!(scale >= 0.0) || !std::isfinite(scale)) {
                fail(diag::invalidValue(),
                     "attention scale must be finite and >= 0",
                     callExpr.span);
            }
            requireFloatSlot(0, "q");
            requireFloatSlot(1, "k");
            requireFloatSlot(2, "v");
            if (args.size() > 3) requireFloatSlot(3, "mask");
            for (std::size_t i = 0; i < 3 && i < args.size(); ++i) {
                ShapeInfo s = argShape(i);
                if (s.known && (s.isScalar || s.rank() < 2)) {
                    fail(diag::invalidShape(),
                         "attention tensor argument must have rank >= 2",
                         spanAt(i));
                }
            }
            if (hasHeadDim && headDim > 0) {
                ShapeInfo q = argShape(0);
                if (q.known && !q.isScalar && q.rank() >= 1) {
                    Dim last = q.dims.back();
                    if (last.kind == Dim::Kind::Literal && last.value != 0 &&
                        last.value != headDim) {
                        fail(diag::shapeMismatch(),
                             "attention q last dimension does not match head_dim",
                             spanAt(0));
                    }
                }
            }
            outputs.push_back(makeOutput(argShape(0), argDtype(0)));
            break;
        }
        case 14: { // cross_entropy
            requireFloatSlot(0, "logits");
            requireIntOnly(1, "targets");
            std::string reduction = "mean";
            valueAsStringAttr(attrs, "reduction", reduction);
            ShapeInfo logits = argShape(0), targets = argShape(1);
            if (logits.known && targets.known && !logits.isScalar &&
                !targets.isScalar) {
                if (logits.rank() < targets.rank()) {
                    fail(diag::shapeMismatch(),
                         "cross_entropy logits rank must be >= targets rank",
                         callExpr.span);
                } else if (logits.rank() > targets.rank() &&
                           logits.rank() != targets.rank() + 1) {
                    fail(diag::shapeMismatch(),
                         "cross_entropy logits and targets ranks are incompatible",
                         callExpr.span);
                }
            }
            TypeInfo out = reduction == "none"
                               ? TypeInfo::tensor(targets,
                                                  argDtype(0).empty()
                                                      ? std::string("f32")
                                                      : argDtype(0))
                               : scalarOutput(argDtype(0).empty()
                                                  ? std::string("f32")
                                                  : argDtype(0));
            outputs.push_back(out);
            break;
        }
        case 15: { // mse
            requireFloatSlot(0, "pred");
            requireFloatSlot(1, "target");
            std::string reduction = "mean";
            valueAsStringAttr(attrs, "reduction", reduction);
            ShapeInfo a = argShape(0), b = argShape(1), outShape;
            if (a.known && b.known && !broadcast(a, b, outShape)) {
                fail(diag::shapeMismatch(),
                     "mse inputs are not broadcast-compatible",
                     callExpr.span);
            }
            TypeInfo out = reduction == "none"
                               ? makeOutput(outShape, argDtype(0))
                               : scalarOutput(argDtype(0).empty()
                                                  ? std::string("f32")
                                                  : argDtype(0));
            outputs.push_back(out);
            break;
        }
        case 16:
        case 17: { // add / mul
            requireFloatSlot(0, "a");
            requireFloatSlot(1, "b");
            ShapeInfo outShape;
            if (!broadcast(argShape(0), argShape(1), outShape)) {
                fail(diag::shapeMismatch(),
                     name + " inputs are not broadcast-compatible",
                     callExpr.span);
            }
            outputs.push_back(makeOutput(outShape, argDtype(0)));
            break;
        }
        case 18: { // reshape
            requireFloatSlot(0, "x");
            std::vector<std::int64_t> dims;
            if (!valueAsIntListAttr(attrs, "shape", dims)) {
                fail(diag::invalidValue(),
                     "reshape requires an integer array attribute 'shape'",
                     callExpr.span);
                outputs.push_back(TypeInfo::error());
                break;
            }
            if (dims.empty() || dims.size() > 8) {
                fail(diag::invalidShape(),
                     "reshape shape must contain 1..8 dimensions",
                     callExpr.span);
            }
            int minusPos = -1;
            for (std::size_t i = 0; i < dims.size(); ++i) {
                if (dims[i] == -1) {
                    if (minusPos >= 0) {
                        fail(diag::invalidShape(),
                             "reshape shape may contain at most one -1",
                             callExpr.span);
                    }
                    minusPos = static_cast<int>(i);
                } else if (dims[i] <= 0) {
                    fail(diag::invalidShape(),
                         "reshape dimensions must be positive or -1",
                         callExpr.span);
                }
            }
            ShapeInfo in = argShape(0), out;
            out.known = true;
            out.isScalar = false;
            bool inputElemsKnown = in.known && !in.isScalar;
            std::uint64_t inElems = 1;
            if (inputElemsKnown) {
                for (const Dim& d : in.dims) {
                    if (d.kind != Dim::Kind::Literal || d.value <= 0) {
                        inputElemsKnown = false;
                        break;
                    }
                    if (inElems > (1ULL << 48) /
                                      static_cast<std::uint64_t>(d.value)) {
                        inputElemsKnown = false;
                        break;
                    }
                    inElems *= static_cast<std::uint64_t>(d.value);
                }
            }
            std::uint64_t specified = 1;
            bool specifiedKnown = true;
            for (std::size_t i = 0; i < dims.size(); ++i) {
                if (static_cast<int>(i) == minusPos) continue;
                if (dims[i] > 0) {
                    if (specifiedKnown &&
                        specified > (1ULL << 48) /
                                        static_cast<std::uint64_t>(dims[i])) {
                        specifiedKnown = false;
                    } else if (specifiedKnown) {
                        specified *= static_cast<std::uint64_t>(dims[i]);
                    }
                    out.dims.push_back(Dim::literal(dims[i]));
                } else {
                    out.dims.push_back(Dim::literal(0));
                }
            }
            if (minusPos >= 0) {
                if (inputElemsKnown && specifiedKnown && specified != 0 &&
                    inElems % specified == 0) {
                    out.dims[static_cast<std::size_t>(minusPos)] =
                        Dim::literal(static_cast<std::int64_t>(inElems /
                                                               specified));
                } else {
                    out.dims[static_cast<std::size_t>(minusPos)] =
                        Dim::unknown();
                }
            } else if (inputElemsKnown && specifiedKnown &&
                       inElems != specified) {
                fail(diag::shapeMismatch(),
                     "reshape element count does not match input tensor",
                     callExpr.span);
            }
            outputs.push_back(makeOutput(out, argDtype(0)));
            break;
        }
        case 19: { // transpose
            requireFloatSlot(0, "x");
            ShapeInfo in = argShape(0);
            std::vector<std::int64_t> perm;
            bool hasPerm = valueAsIntListAttr(attrs, "perm", perm);
            int rank = in.known && !in.isScalar ? in.rank() : -1;
            if (!hasPerm) {
                if (rank >= 0) {
                    perm.clear();
                    for (int i = rank - 1; i >= 0; --i) perm.push_back(i);
                    std::vector<Value> vals;
                    for (std::int64_t v : perm) {
                        vals.push_back(Value::makeInt(v));
                    }
                    attrs["perm"] = Value::makeList(std::move(vals));
                }
            }
            if (hasPerm) {
                if (rank >= 0 && static_cast<int>(perm.size()) != rank) {
                    fail(diag::invalidValue(),
                         "transpose perm length must equal input rank",
                         callExpr.span);
                }
                if (perm.size() > 8) {
                    fail(diag::invalidValue(),
                         "transpose perm may contain at most 8 axes",
                         callExpr.span);
                }
                std::set<std::int64_t> seen;
                for (std::int64_t v : perm) {
                    if (v < 0 || (rank >= 0 && v >= rank)) {
                        fail(diag::invalidValue(),
                             "transpose perm values must be in [0, rank-1]",
                             callExpr.span);
                        break;
                    }
                    if (!seen.insert(v).second) {
                        fail(diag::invalidValue(),
                             "transpose perm must be a permutation",
                             callExpr.span);
                        break;
                    }
                }
            }
            ShapeInfo out;
            if (in.known && !in.isScalar && hasPerm &&
                static_cast<int>(perm.size()) == in.rank()) {
                out.known = true;
                out.isScalar = false;
                bool valid = true;
                for (std::int64_t v : perm) {
                    if (v < 0 || v >= in.rank()) valid = false;
                }
                if (valid) {
                    for (std::int64_t v : perm) {
                        out.dims.push_back(in.dims[static_cast<std::size_t>(v)]);
                    }
                } else {
                    out = ShapeInfo::unknown();
                }
            }
            outputs.push_back(makeOutput(out, argDtype(0)));
            break;
        }
        case 20: { // concat
            std::string firstDtype = args.empty() ? std::string() : argDtype(0);
            requireFloatSlot(0, "a");
            for (std::size_t i = 0; i < args.size(); ++i) {
                requireFloatSlot(i, paramNameAt(i));
                if (i > 0 && !argDtype(i).empty() && !firstDtype.empty() &&
                    argDtype(i) != firstDtype) {
                    fail(diag::typeMismatch(),
                         "concat inputs must all have the same dtype",
                         spanAt(i));
                }
            }
            std::int64_t axis = 0;
            valueAsIntAttr(attrs, "axis", axis);
            int normAxis = 0;
            int rank = -1;
            ShapeInfo first = argShape(0);
            if (first.known && !first.isScalar) rank = first.rank();
            if (first.known && first.isScalar) {
                fail(diag::invalidShape(), "concat inputs must have rank >= 1",
                     spanAt(0));
            }
            if (rank >= 0) {
                if (!normalizeAxis(axis, rank, normAxis, name, callExpr.span,
                                   report)) {
                    ok = false;
                }
            }
            ShapeInfo out;
            if (first.known && rank >= 0) {
                out.known = true;
                out.isScalar = false;
                out.dims = first.dims;
                for (std::size_t ai = 1; ai < args.size(); ++ai) {
                    ShapeInfo s = argShape(ai);
                    if (!s.known) continue;
                    if (s.isScalar || s.rank() != rank) {
                        fail(diag::shapeMismatch(),
                             "concat inputs must all have the same rank",
                             spanAt(ai));
                        continue;
                    }
                    for (int d = 0; d < rank; ++d) {
                        if (d == normAxis) continue;
                        Dim x = out.dims[static_cast<std::size_t>(d)];
                        Dim y = s.dims[static_cast<std::size_t>(d)];
                        if (x.kind == Dim::Kind::Literal &&
                            y.kind == Dim::Kind::Literal && x.value != 0 &&
                            y.value != 0 && x.value != y.value) {
                            fail(diag::shapeMismatch(),
                                 "concat non-axis dimensions do not match",
                                 spanAt(ai));
                        }
                    }
                }
                if (rank > 0) {
                    bool allKnown = true;
                    std::int64_t sum = 0;
                    for (std::size_t ai = 0; ai < args.size(); ++ai) {
                        ShapeInfo s = argShape(ai);
                        if (!s.known || s.isScalar || s.rank() != rank) {
                            allKnown = false;
                            continue;
                        }
                        Dim d = s.dims[static_cast<std::size_t>(normAxis)];
                        if (d.kind != Dim::Kind::Literal || d.value <= 0) {
                            allKnown = false;
                        } else {
                            sum += d.value;
                        }
                    }
                    out.dims[static_cast<std::size_t>(normAxis)] =
                        allKnown ? Dim::literal(sum) : Dim::unknown();
                }
            }
            outputs.push_back(makeOutput(out, firstDtype));
            break;
        }
        case 21: { // cast
            std::string dtype;
            if (!valueAsStringAttr(attrs, "dtype", dtype) ||
                (dtype != "f32" && dtype != "f16" && dtype != "i32" &&
                 dtype != "u8")) {
                fail(diag::invalidValue(),
                     "cast dtype must be one of f32, f16, i32, u8",
                     callExpr.span);
            }
            if (!args.empty() && args[0].kind == TypeInfo::Kind::Tensor &&
                !args[0].name.empty() && args[0].name != "f32" &&
                args[0].name != "f16" && args[0].name != "i8" &&
                args[0].name != "i4" && args[0].name != "i32" &&
                args[0].name != "u8") {
                fail(diag::typeMismatch(),
                     "cast does not support input dtype " + args[0].name,
                     spanAt(0));
            }
            outputs.push_back(makeOutput(argShape(0), dtype));
            break;
        }
        case 22: { // quantize
            std::string dtype, scheme;
            valueAsStringAttr(attrs, "dtype", dtype);
            valueAsStringAttr(attrs, "scheme", scheme);
            requireFloatOnly(0, "x");
            std::int64_t axis = 0, groupSize = 0;
            valueAsIntAttr(attrs, "axis", axis);
            valueAsIntAttr(attrs, "group_size", groupSize);
            if (dtype != "i8" && dtype != "i4") {
                fail(diag::invalidValue(),
                     "quantize dtype must be i8 or i4", callExpr.span);
            }
            ShapeInfo x = argShape(0);
            int rank = x.known && !x.isScalar ? x.rank() : -1;
            std::int64_t count = 1;
            bool countKnown = true;
            if (scheme == "per_tensor") {
                count = 1;
            } else if (scheme == "per_channel") {
                if (!hasExplicitAttribute(callExpr.attributes, "axis")) {
                    fail(diag::missingAttr(),
                         "quantize per_channel scheme requires attribute 'axis'",
                         callExpr.span);
                }
                int normAxis = 0;
                if (rank >= 0) {
                    if (!normalizeAxis(axis, rank, normAxis, "quantize",
                                       callExpr.span, report)) {
                        ok = false;
                    } else {
                        Dim d = x.dims[static_cast<std::size_t>(normAxis)];
                        if (d.kind == Dim::Kind::Literal && d.value > 0) {
                            count = d.value;
                        } else {
                            countKnown = false;
                        }
                    }
                } else {
                    countKnown = false;
                }
            } else if (scheme == "per_group") {
                if (!hasExplicitAttribute(callExpr.attributes, "axis") ||
                    !hasExplicitAttribute(callExpr.attributes, "group_size")) {
                    fail(diag::missingAttr(),
                         "quantize per_group scheme requires 'axis' and 'group_size'",
                         callExpr.span);
                }
                int normAxis = 0;
                if (rank >= 0) {
                    normalizeAxis(axis, rank, normAxis, "quantize",
                                  callExpr.span, report);
                }
                if (groupSize < 16 || groupSize > 1024 ||
                    (groupSize & (groupSize - 1)) != 0) {
                    fail(diag::invalidValue(),
                         "quantize group_size must be a power of two in [16, 1024]",
                         callExpr.span);
                }
                if (x.known && !x.isScalar && x.rank() >= 1) {
                    Dim last = x.dims.back();
                    if (last.kind == Dim::Kind::Literal && last.value > 0 &&
                        groupSize > 0) {
                        count = (last.value + groupSize - 1) / groupSize;
                    } else {
                        countKnown = false;
                    }
                } else {
                    countKnown = false;
                }
            } else {
                fail(diag::invalidValue(),
                     "quantize scheme must be per_tensor, per_channel, or per_group",
                     callExpr.span);
            }
            ShapeInfo qshape = x;
            ShapeInfo stat;
            stat.known = true;
            stat.isScalar = false;
            stat.dims.push_back(countKnown ? Dim::literal(count)
                                           : Dim::unknown());
            outputs.push_back(makeOutput(qshape, dtype));
            outputs.push_back(TypeInfo::tensor(stat, "f32"));
            outputs.push_back(TypeInfo::tensor(stat, "i32"));
            break;
        }
        case 23: { // dequantize
            std::string dtype, scheme;
            valueAsStringAttr(attrs, "dtype", dtype);
            valueAsStringAttr(attrs, "scheme", scheme);
            std::int64_t axis = 0, groupSize = 0;
            valueAsIntAttr(attrs, "axis", axis);
            valueAsIntAttr(attrs, "group_size", groupSize);
            if (dtype != "i8" && dtype != "i4") {
                fail(diag::invalidValue(),
                     "dequantize dtype must be i8 or i4", callExpr.span);
            }
            if (!args.empty() && args[0].kind == TypeInfo::Kind::Tensor &&
                !args[0].name.empty() && args[0].name != dtype) {
                fail(diag::typeMismatch(),
                     "dequantize input dtype " + args[0].name +
                         " does not match dtype attribute " + dtype,
                     spanAt(0));
            }
            ShapeInfo q = argShape(0);
            int rank = q.known && !q.isScalar ? q.rank() : -1;
            if (scheme == "per_channel" || scheme == "per_group") {
                int normAxis = 0;
                if (!hasExplicitAttribute(callExpr.attributes, "axis")) {
                    fail(diag::missingAttr(),
                         "dequantize " + scheme +
                             " scheme requires attribute 'axis'",
                         callExpr.span);
                } else if (rank >= 0) {
                    if (!normalizeAxis(axis, rank, normAxis, "dequantize",
                                       callExpr.span, report)) {
                        ok = false;
                    }
                }
            }
            if (scheme == "per_group") {
                if (!hasExplicitAttribute(callExpr.attributes, "group_size") ||
                    groupSize < 16 || groupSize > 1024 ||
                    (groupSize & (groupSize - 1)) != 0) {
                    fail(diag::missingAttr(),
                         "dequantize per_group requires group_size as a power of two in [16, 1024]",
                         callExpr.span);
                }
            } else if (scheme != "per_tensor" && scheme != "per_channel") {
                if (scheme != "per_group") {
                    fail(diag::invalidValue(),
                         "dequantize scheme must be per_tensor, per_channel, or per_group",
                         callExpr.span);
                }
            }
            outputs.push_back(makeOutput(q, "f32"));
            break;
        }
        default:
            fail(diag::unknownOp(), "unsupported built-in op '" + name + "'",
                 callExpr.span);
            break;
    }
    if (outputs.size() < static_cast<std::size_t>(sig.outputCount)) {
        outputs.resize(static_cast<std::size_t>(sig.outputCount),
                       TypeInfo::error());
    } else if (outputs.size() > static_cast<std::size_t>(sig.outputCount)) {
        outputs.resize(static_cast<std::size_t>(sig.outputCount));
    }
    if (!ok) {
        // Keep inferred output arity, but mark individual types as errors.
        // (Outputs are sized above so callers can still bind the LHS count.)
    }
    return ok;
}



// ---- graph validation -----------------------------------------------------

void Analyzer::detectGraphCycles(const GraphDeps& deps, ModuleEnv* env) {
    (void)env;
    std::map<std::string, int> color;
    std::set<std::string> reported;
    std::function<void(const std::string&)> dfs = [&](const std::string& u) {
        color[u] = 1;
        auto it = deps.edges.find(u);
        if (it != deps.edges.end()) {
            for (const std::string& v : it->second) {
                if (color[v] == 1) {
                    if (reported.insert(u + "->" + v).second) {
                        Span sp = Span{};
                        auto sit = deps.spans.find(u);
                        if (sit != deps.spans.end()) sp = sit->second;
                        error(diag::cycle(),
                              "cyclic dependency in graph: '" + u +
                                  "' depends on '" + v + "'",
                              sp);
                    }
                } else if (color[v] == 0) {
                    dfs(v);
                }
            }
        }
        color[u] = 2;
    };
    for (const auto& kv : deps.edges) {
        if (color[kv.first] == 0) dfs(kv.first);
    }
}

bool Analyzer::checkGraphNodeCall(const Expr& expr, Scope& scope, bool record,
                                  CallInfo& info,
                                  std::vector<Span>& argSpans) {
    (void)record;
    argSpans.clear();
    if (expr.kind != Expr::Kind::Call) return false;
    for (const CallArg& arg : expr.args) {
        argSpans.push_back(arg.value ? arg.value->span : arg.span);
    }
    info = checkCallExpr(expr, scope, true);
    return info.valid;
}

void Analyzer::validateGraph(const GraphDecl& graph, const ModelDecl& model,
                             ModuleEnv* env, bool record, Scope& modelScope) {
    if (graph.name.empty()) {
        error(diag::graphStructure(), "graph must have a name", graph.span);
    }
    Scope scope = modelScope;
    scope.graphContext = true;
    scope.opBody = false;
    scope.model = &model;
    scope.env = env;

    std::map<std::string, std::string> producers;
    std::set<std::string> allNodeLhs;
    std::set<std::string> nodeCanonical;
    for (std::size_t ni = 0; ni < graph.nodes.size(); ++ni) {
        const GraphNode& node = graph.nodes[ni];
        std::string canonical =
            node.lhs.empty() ? ("__node_" + std::to_string(ni)) : node.lhs[0];
        nodeCanonical.insert(canonical);
        for (const std::string& lhs : node.lhs) {
            if (lhs.empty()) continue;
            allNodeLhs.insert(lhs);
            if (producers.find(lhs) == producers.end()) {
                producers[lhs] = canonical;
            }
        }
    }
    std::set<std::string> future = allNodeLhs;
    std::map<std::string, std::set<std::string>> deps;
    scope.futureNodes = &future;
    scope.producers = &producers;
    scope.deps = &deps;

    GraphInfo ginfo;
    ginfo.name = graph.name;
    ginfo.span = graph.span;

    // Local/imported tensor names are value-namespace entries for collision
    // checks in the graph.
    std::set<std::string> reservedNames;
    for (const TensorDecl& t : model.tensors) {
        if (!t.name.empty()) reservedNames.insert(t.name);
    }
    if (env) {
        for (const auto& kv : env->importedTensors) reservedNames.insert(kv.first);
    }
    std::set<std::string> declared;
    std::set<std::string> inputNames;
    std::set<std::string> outputNames;

    // Collect output names first for collision detection with inputs/nodes.
    for (const GraphIO& io : graph.ios) {
        if (io.direction == GraphIO::Direction::Output && !io.name.empty()) {
            if (!outputNames.insert(io.name).second) {
                error(diag::duplicate(),
                      "duplicate graph output '" + io.name + "'", io.span);
            }
        }
    }
    std::size_t inputCount = 0;
    for (const GraphIO& io : graph.ios) {
        if (io.direction != GraphIO::Direction::Input) continue;
        ++inputCount;
        if (io.name.empty()) continue;
        if (!inputNames.insert(io.name).second) {
            error(diag::duplicate(),
                  "duplicate graph input '" + io.name + "'", io.span);
            continue;
        }
        if (reservedNames.count(io.name) || outputNames.count(io.name) ||
            allNodeLhs.count(io.name)) {
            error(diag::duplicate(),
                  "graph input '" + io.name +
                      "' collides with another tensor, node, or output identifier",
                  io.span);
        }
        TypeInfo t;
        evalTypeExpr(io.type, "graphInput", t, true);
        if (!io.name.empty()) {
            scope.values[io.name] = t;
            declared.insert(io.name);
        }
        GraphValueInfo vi;
        vi.name = io.name;
        vi.type = t;
        vi.span = io.span;
        ginfo.inputs.push_back(vi);
        if (record) {
            Symbol sym;
            sym.name = io.name;
            sym.kind = SymbolKind::Input;
            sym.type = t;
            sym.span = io.span;
            result_.symbols.define(sym);
        }
    }

    for (std::size_t ni = 0; ni < graph.nodes.size(); ++ni) {
        const GraphNode& node = graph.nodes[ni];
        std::string canonical =
            node.lhs.empty() ? ("__node_" + std::to_string(ni)) : node.lhs[0];
        scope.nodeName = canonical;
        if (node.lhs.empty()) {
            error(diag::arity(),
                  "graph node must bind at least one output identifier",
                  node.span);
        }
        for (std::size_t li = 0; li < node.lhs.size(); ++li) {
            const std::string& lhs = node.lhs[li];
            if (lhs.empty()) continue;
            Span lsp = li < node.lhsSpans.size() ? node.lhsSpans[li]
                                                  : node.span;
            if (declared.count(lhs) || reservedNames.count(lhs)) {
                error(diag::duplicate(),
                      "node output '" + lhs +
                          "' collides with an existing input, tensor, or binding",
                      lsp);
            }
            declared.insert(lhs);
        }
        if (!node.value || node.value->kind == Expr::Kind::Error) {
            continue;
        }
        if (node.value->kind != Expr::Kind::Call) {
            error(diag::unknownOp(),
                  "node right-hand side must be a call to an op",
                  node.value->span);
            continue;
        }
        CallInfo info;
        std::vector<Span> argSpans;
        checkGraphNodeCall(*node.value, scope, record, info, argSpans);
        std::vector<TypeInfo> outputs = info.outputs;
        if (outputs.empty()) {
            outputs.push_back(TypeInfo::error());
        }
        if (node.lhs.size() != outputs.size()) {
            error(diag::arity(),
                  "node binds " + std::to_string(node.lhs.size()) +
                      " output(s), but op '" +
                      (info.name.empty() ? std::string("<unknown>") : info.name) +
                      "' produces " + std::to_string(outputs.size()),
                  node.span);
        }
        for (std::size_t li = 0; li < node.lhs.size(); ++li) {
            const std::string& lhs = node.lhs[li];
            if (lhs.empty()) continue;
            TypeInfo t = li < outputs.size() ? outputs[li]
                                             : TypeInfo::error();
            if (scope.values.find(lhs) == scope.values.end()) {
                scope.values[lhs] = t;
            }
            GraphNodeInfo niInfo;
            niInfo.name = lhs;
            niInfo.type = t;
            niInfo.opName = info.name;
            niInfo.lhs = node.lhs;
            niInfo.attributes = info.attrs;
            niInfo.span = node.span;
            ginfo.nodes.push_back(niInfo);
            if (record) {
                Symbol sym;
                sym.name = lhs;
                sym.kind = SymbolKind::Node;
                sym.type = t;
                sym.span = node.span;
                sym.detail = info.name;
                result_.symbols.define(sym);
            }
        }
        // Remove now-bound LHS from the future set.
        for (const std::string& lhs : node.lhs) future.erase(lhs);
    }

    std::map<std::string, TypeInfo> trainValues = scope.values;
    std::vector<GraphValueInfo> outputInfos;
    for (const GraphIO& io : graph.ios) {
        if (io.direction != GraphIO::Direction::Output) continue;
        if (io.name.empty()) continue;
        if (reservedNames.count(io.name)) {
            error(diag::duplicate(),
                  "graph output '" + io.name +
                      "' collides with a tensor name",
                  io.span);
        }
        TypeInfo t = TypeInfo::error();
        if (!io.source || io.source->kind != Expr::Kind::Ident) {
            error(diag::unknownOp(),
                  "graph output '" + io.name +
                      "' must reference a value identifier",
                  io.source ? io.source->span : io.span);
        } else {
            auto vit = scope.values.find(io.source->name);
            if (vit == scope.values.end()) {
                error(diag::unresolved(),
                      "graph output '" + io.name +
                          "' references undefined value '" + io.source->name +
                          "'",
                      io.source->span);
            } else {
                t = vit->second;
            }
        }
        GraphValueInfo vi;
        vi.name = io.name;
        vi.type = t;
        vi.span = io.span;
        outputInfos.push_back(vi);
        trainValues[io.name] = t;
        if (record) {
            Symbol sym;
            sym.name = io.name;
            sym.kind = SymbolKind::Output;
            sym.type = t;
            sym.span = io.span;
            result_.symbols.define(sym);
        }
    }
    ginfo.outputs = outputInfos;
    trainValues_ = trainValues;

    if (inputCount == 0) {
        error(diag::graphStructure(),
              "graph '" + graph.name + "' must declare at least one input",
              graph.span);
    }
    if (outputInfos.empty()) {
        error(diag::graphStructure(),
              "graph '" + graph.name + "' must declare at least one output",
              graph.span);
    }

    GraphDeps gdeps;
    for (const auto& kv : deps) {
        std::vector<std::string> targets(kv.second.begin(), kv.second.end());
        gdeps.edges[kv.first] = std::move(targets);
        gdeps.spans[kv.first] = graph.span;
    }
    if (!gdeps.edges.empty()) detectGraphCycles(gdeps, env);

    if (record) {
        result_.graphs[graph.name] = ginfo;
        result_.graphName = graph.name;
        Symbol gs;
        gs.name = graph.name;
        gs.kind = SymbolKind::Graph;
        gs.span = graph.span;
        result_.symbols.define(gs);
        for (const TensorDecl& t : model.tensors) {
            auto it = result_.tensors.find(t.name);
            if (it == result_.tensors.end()) continue;
            if (scope.tensorUses.count(t.name)) {
                it->second.used = true;
                if (model.hasTrain) {
                    it->second.trainable =
                        scope.trainableTensors.count(t.name) &&
                        isFloatDtype(t.type.dtype) && !it->second.quantized &&
                        !it->second.frozen;
                }
            } else if (model.hasTrain) {
                it->second.trainable = false;
            }
        }
    }
}

// ---- training plan validation ---------------------------------------------

void Analyzer::validateTrain(const ModelDecl& model, const Scope& modelScope,
                             bool record) {
    if (!model.hasTrain) return;
    if (record) result_.hasTrain = true;
    std::map<std::string, Value> outConfig;
    std::set<std::string> seen;
    static const std::set<std::string> allowed = {
        "dataset", "loss", "optimizer", "epochs", "batch_size", "seed",
        "shuffle", "checkpoint", "grad_accum", "max_steps"};
    bool haveDataset = false, haveLoss = false, haveOptimizer = false;

    auto trainSpan = [&](const TrainEntry& e) {
        return e.span.empty() ? model.train.span : e.span;
    };

    for (const TrainEntry& entry : model.train.entries) {
        if (!seen.insert(entry.key).second) {
            error(diag::duplicate(),
                  "duplicate train key '" + entry.key + "'", trainSpan(entry));
            continue;
        }
        if (allowed.find(entry.key) == allowed.end()) {
            error(diag::trainError(),
                  "unknown train key '" + entry.key + "'", trainSpan(entry),
                  "valid keys: dataset, loss, optimizer, epochs, batch_size, seed, shuffle, checkpoint, grad_accum, max_steps");
            continue;
        }
        if (entry.key == "dataset") {
            haveDataset = true;
            EvalResult r = evalConstExpr(entry.value);
            if (!r.ok || r.value.kind != Value::Kind::String) {
                error(diag::trainError(),
                      "train dataset must be a string path", trainSpan(entry));
            } else if (r.value.stringValue.empty()) {
                error(diag::trainError(),
                      "train dataset path must not be empty", trainSpan(entry));
            } else {
                std::string resolved;
                resolveDataPath(r.value.stringValue, trainSpan(entry), resolved,
                                true);
                outConfig["dataset"] = r.value;
            }
            continue;
        }
        if (entry.key == "checkpoint") {
            EvalResult r = evalConstExpr(entry.value);
            if (!r.ok || r.value.kind != Value::Kind::String) {
                error(diag::trainError(),
                      "train checkpoint must be a string path", trainSpan(entry));
            } else if (r.value.stringValue.empty()) {
                error(diag::trainError(),
                      "train checkpoint path must not be empty",
                      trainSpan(entry));
            } else {
                std::string resolved;
                resolveDataPath(r.value.stringValue, trainSpan(entry), resolved,
                                true);
                outConfig["checkpoint"] = r.value;
            }
            continue;
        }
        if (entry.key == "loss") {
            haveLoss = true;
            if (!entry.value || entry.value->kind != Expr::Kind::Call ||
                !entry.value->base) {
                error(diag::trainError(),
                      "train loss must be a cross_entropy or mse call",
                      trainSpan(entry));
                continue;
            }
            bool qualified = false;
            std::string alias;
            std::string callee =
                calleeName(*entry.value->base, qualified, alias);
            if (qualified || (callee != "cross_entropy" && callee != "mse")) {
                error(diag::trainError(),
                      "train loss must call built-in cross_entropy or mse, found '" +
                          (callee.empty() ? std::string("<invalid>") : callee) +
                          "'",
                      trainSpan(entry));
                continue;
            }
            outConfig["loss"] = Value::makeString(callee);
            Scope trainScope;
            trainScope.model = &model;
            trainScope.env = modelScope.env;
            trainScope.graphContext = false;
            trainScope.opBody = false;
            for (const auto& kv : trainValues_) {
                trainScope.values[kv.first] = kv.second;
            }
            for (const CallArg& arg : entry.value->args) {
                if (!arg.value) continue;
                if (arg.value->kind == Expr::Kind::Ident) {
                    const std::string& name = arg.value->name;
                    if (trainValues_.find(name) != trainValues_.end()) {
                        trainScope.values[name] = trainValues_[name];
                    } else if (findTensorByIdent(name, modelScope)) {
                        error(diag::typeMismatch(),
                              "tensor '" + name +
                                  "' cannot be used as a train loss argument",
                              arg.value->span);
                        trainScope.values[name] = TypeInfo::error();
                    } else {
                        error(diag::trainError(),
                              "train loss argument '" + name +
                                  "' is not a graph input or node output",
                              arg.value->span);
                        trainScope.values[name] = TypeInfo::error();
                    }
                } else if (arg.value->kind == Expr::Kind::Member) {
                    if (findTensorByIdent(arg.value->name, modelScope) ||
                        resolveTensorName(*arg.value, modelScope, false)) {
                        error(diag::typeMismatch(),
                              "tensor cannot be used as a train loss argument",
                              arg.value->span);
                    } else {
                        error(diag::trainError(),
                              "train loss argument is not a graph value",
                              arg.value->span);
                    }
                } else {
                    error(diag::trainError(),
                          "train loss arguments must reference graph values",
                          arg.value->span);
                }
            }
            checkCallExpr(*entry.value, trainScope, true);
            continue;
        }
        if (entry.key == "optimizer") {
            haveOptimizer = true;
            if (!entry.value || entry.value->kind != Expr::Kind::Call ||
                !entry.value->base) {
                error(diag::trainError(),
                      "train optimizer must be 'sgd { ... }' or 'adamw { ... }'",
                      trainSpan(entry));
                continue;
            }
            bool qualified = false;
            std::string alias;
            std::string optName =
                calleeName(*entry.value->base, qualified, alias);
            if (qualified || (optName != "sgd" && optName != "adamw")) {
                error(diag::trainError(),
                      "unknown optimizer '" +
                          (optName.empty() ? std::string("<invalid>") : optName) +
                          "'; valid optimizers: sgd, adamw",
                      trainSpan(entry));
                continue;
            }
            OpSignature sig;
            sig.name = optName;
            if (optName == "sgd") {
                auto lr = makeAttr("lr", tyFloat(), true);
                lr.positive = true;
                auto mom = makeAttr("momentum", tyFloat(), false, true,
                                    Value::makeFloat(0.0));
                mom.hasMin = true;
                mom.minValue = 0.0;
                auto wd = makeAttr("weight_decay", tyFloat(), false, true,
                                   Value::makeFloat(0.0));
                wd.nonNegative = true;
                auto nest = makeAttr("nesterov", tyBool(), false, true,
                                     Value::makeBool(false));
                sig.attributes = {lr, mom, wd, nest};
            } else {
                auto lr = makeAttr("lr", tyFloat(), true);
                lr.positive = true;
                auto wd = makeAttr("weight_decay", tyFloat(), false, true,
                                   Value::makeFloat(0.01));
                wd.nonNegative = true;
                auto b1 = makeAttr("beta1", tyFloat(), false, true,
                                   Value::makeFloat(0.9));
                b1.hasMin = true;
                b1.minValue = 0.0;
                auto b2 = makeAttr("beta2", tyFloat(), false, true,
                                   Value::makeFloat(0.999));
                b2.hasMin = true;
                b2.minValue = 0.0;
                auto eps = makeAttr("eps", tyFloat(), false, true,
                                    Value::makeFloat(1e-8));
                eps.positive = true;
                sig.attributes = {lr, wd, b1, b2, eps};
            }
            std::map<std::string, Value> attrs;
            validateAttributes(sig, entry.value->attributes, optName, attrs,
                               true);
            for (const auto& kv : attrs) {
                if (kv.first == "momentum" || kv.first == "beta1" ||
                    kv.first == "beta2") {
                    double v = kv.second.asFloat(0.0);
                    if (v >= 1.0) {
                        error(diag::invalidValue(),
                              "optimizer '" + optName + "' attribute '" +
                                  kv.first + "' must be in [0, 1)",
                              trainSpan(entry));
                    }
                }
            }
            outConfig["optimizer"] = Value::makeString(optName);
            for (const auto& kv : attrs) {
                outConfig["optimizer." + kv.first] = kv.second;
            }
            continue;
        }
        // Scalar / bool keys.
        EvalResult r = evalConstExpr(entry.value);
        if (!r.ok) {
            error(diag::trainError(),
                  "train key '" + entry.key + "' must be a constant value: " +
                      r.message,
                  trainSpan(entry));
            continue;
        }
        const Value& v = r.value;
        if (entry.key == "epochs" || entry.key == "batch_size" ||
            entry.key == "seed" || entry.key == "grad_accum" ||
            entry.key == "max_steps") {
            if (v.kind != Value::Kind::Int) {
                error(diag::trainError(),
                      "train key '" + entry.key + "' must be an integer",
                      trainSpan(entry));
                continue;
            }
            if (entry.key == "epochs" && v.intValue < 1) {
                error(diag::trainError(), "train epochs must be >= 1",
                      trainSpan(entry));
            } else if (entry.key == "batch_size" &&
                       (v.intValue < 1 || v.intValue > (1LL << 20))) {
                error(diag::trainError(),
                      "train batch_size must be in [1, 1048576]",
                      trainSpan(entry));
            } else if (entry.key == "grad_accum" && v.intValue < 1) {
                error(diag::trainError(), "train grad_accum must be >= 1",
                      trainSpan(entry));
            } else if (entry.key == "max_steps" && v.intValue < 0) {
                error(diag::trainError(), "train max_steps must be >= 0",
                      trainSpan(entry));
            }
            outConfig[entry.key] = v;
            continue;
        }
        if (entry.key == "shuffle") {
            if (v.kind != Value::Kind::Bool) {
                error(diag::trainError(),
                      "train shuffle must be a boolean", trainSpan(entry));
            } else {
                outConfig["shuffle"] = v;
            }
            continue;
        }
    }
    if (!haveDataset) {
        error(diag::trainError(), "train block is missing required key 'dataset'",
              model.train.span);
    }
    if (!haveLoss) {
        error(diag::trainError(), "train block is missing required key 'loss'",
              model.train.span);
    }
    if (!haveOptimizer) {
        error(diag::trainError(), "train block is missing required key 'optimizer'",
              model.train.span);
    }
    if (record) result_.trainConfig = std::move(outConfig);
}

// ---- model validation -----------------------------------------------------

void Analyzer::validateModel(const ModelDecl& model, ModuleEnv* env,
                             bool record) {
    if (record) {
        result_.hasModel = true;
        result_.modelName = model.name;
    }
    if (record) {
        Symbol ms;
        ms.name = model.name;
        ms.kind = SymbolKind::Model;
        ms.span = model.span;
        result_.symbols.define(ms);
    }
    validateMeta(model, record);
    validateTokenizer(model, record);
    validateTensors(model, env, record);
    validateModelOps(model, env, record);

    Scope modelScope;
    modelScope.model = &model;
    modelScope.env = env;
    for (const TensorDecl& t : model.tensors) {
        if (t.name.empty()) continue;
        if (modelScope.localTensors.find(t.name) ==
            modelScope.localTensors.end()) {
            modelScope.localTensors[t.name] = &t;
        }
    }
    for (const OpDecl& op : model.ops) {
        if (!op.name.empty() &&
            modelScope.localOps.find(op.name) == modelScope.localOps.end()) {
            modelScope.localOps[op.name] = &op;
        }
    }
    if (model.graphs.empty()) {
        error(diag::graphStructure(),
              "model '" + model.name +
                  "' must declare exactly one graph (found none)",
              model.span);
    } else if (model.graphs.size() > 1) {
        error(diag::graphStructure(),
              "model '" + model.name +
                  "' must declare exactly one graph in v2.0 (found " +
                  std::to_string(model.graphs.size()) + ")",
              model.graphs[1].span);
    }
    std::set<std::string> graphNames;
    for (std::size_t i = 0; i < model.graphs.size(); ++i) {
        const GraphDecl& g = model.graphs[i];
        if (!g.name.empty() && !graphNames.insert(g.name).second) {
            error(diag::duplicate(),
                  "duplicate graph declaration '" + g.name + "'", g.span);
        }
        validateGraph(g, model, env, record && i == 0, modelScope);
    }
    if (model.hasTrain) {
        Scope trainBase = modelScope;
        validateTrain(model, trainBase, record);
    } else if (record) {
        result_.hasTrain = false;
    }

    for (const ConfigBlock& block : model.configs) {
        std::vector<std::string> groups;
        if (record) {
            processConfigBlock(block, ConfigBlockKind::Other, groups, true,
                               &result_.configs, &result_.settings);
        } else {
            processConfigBlock(block, ConfigBlockKind::Other, groups, false,
                               nullptr, nullptr);
        }
    }
}

CheckedModule Analyzer::run() {
    std::string rootPath = options_.sourcePath.empty() ? std::string("<input>")
                                                       : options_.sourcePath;
    file_ = rootPath;
    collectUnitEnvs();
    buildModelMap();
    selectedModel_ = selectModel();
    if (selectedModel_) {
        auto eit = modelEnv_.find(selectedModel_);
        if (eit != modelEnv_.end()) selectedEnv_ = eit->second;
        result_.modelSelected = true;
        result_.modelName = selectedModel_->name;
        result_.hasModel = true;
    } else {
        result_.modelSelected = false;
        result_.hasModel = false;
    }
    loadSettingsConfig();
    for (ModuleEnv* env : unitEnvs_) {
        if (!env) continue;
        file_ = env->path.empty() ? rootPath : env->path;
        validateTopLevelOps(env);
    }
    for (const ModelDecl* model : allModels_) {
        if (!model) continue;
        ModuleEnv* env = nullptr;
        auto eit = modelEnv_.find(model);
        if (eit != modelEnv_.end()) env = eit->second;
        file_ = env && !env->path.empty() ? env->path : rootPath;
        bool record = (model == selectedModel_);
        validateModel(*model, env, record);
    }
    file_ = rootPath;
    result_.diagnostics.sortDeterministic();
    return result_;
}


} // namespace

CheckedModule analyze(const Program& program, const SemanticOptions& options) {
    Analyzer analyzer(program, options);
    return analyzer.run();
}

} // namespace qwan::compiler::frontend
