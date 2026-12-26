// QWAN compiler frontend — semantic analysis, symbol tables, type/shape
// checking, constant evaluation and schema-aware settings validation.
// C++17 standard library only.
#pragma once

#include "ast.hpp"
#include "settings.hpp"
#include "source.hpp"

#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

namespace qwan::compiler::frontend {

// ---- constant / static values --------------------------------------------

struct Dim {
    enum class Kind { Unknown, Literal, Symbol };
    Kind kind = Kind::Unknown;
    std::int64_t value = 0;
    std::string symbol;

    static Dim unknown() { return Dim{}; }
    static Dim literal(std::int64_t v) {
        Dim d;
        d.kind = Kind::Literal;
        d.value = v;
        return d;
    }
    static Dim symbol(const std::string& s) {
        Dim d;
        d.kind = Kind::Symbol;
        d.symbol = s;
        return d;
    }
    bool isKnown() const { return kind == Kind::Literal; }
    bool isDynamic() const { return kind == Kind::Symbol; }
    bool equals(const Dim& o) const {
        if (kind != o.kind) return false;
        if (kind == Kind::Literal) return value == o.value;
        if (kind == Kind::Symbol) return symbol == o.symbol;
        return true;
    }
    std::string toString() const;
};

struct ShapeInfo {
    bool known = false;
    bool isScalar = false;
    std::vector<Dim> dims;

    static ShapeInfo unknown() { return ShapeInfo{}; }
    static ShapeInfo scalar() {
        ShapeInfo s;
        s.known = true;
        s.isScalar = true;
        return s;
    }
    int rank() const { return static_cast<int>(dims.size()); }
    bool sameAs(const ShapeInfo& o) const;
    std::string toString() const;
};

struct Value {
    enum class Kind {
        Invalid, Int, Float, Bool, String, Null, Shape, Identifier, List, Raw
    };
    Kind kind = Kind::Invalid;
    std::int64_t intValue = 0;
    double floatValue = 0.0;
    bool boolValue = false;
    std::string stringValue;
    ShapeInfo shape;
    std::vector<Value> list;

    static Value invalid() { return Value{}; }
    static Value makeInt(std::int64_t v) {
        Value x;
        x.kind = Kind::Int;
        x.intValue = v;
        return x;
    }
    static Value makeFloat(double v) {
        Value x;
        x.kind = Kind::Float;
        x.floatValue = v;
        return x;
    }
    static Value makeBool(bool v) {
        Value x;
        x.kind = Kind::Bool;
        x.boolValue = v;
        return x;
    }
    static Value makeString(std::string v) {
        Value x;
        x.kind = Kind::String;
        x.stringValue = std::move(v);
        return x;
    }
    static Value makeNull() {
        Value x;
        x.kind = Kind::Null;
        return x;
    }
    static Value makeShape(ShapeInfo s) {
        Value x;
        x.kind = Kind::Shape;
        x.shape = std::move(s);
        return x;
    }
    static Value makeIdentifier(std::string s) {
        Value x;
        x.kind = Kind::Identifier;
        x.stringValue = std::move(s);
        return x;
    }
    static Value makeRaw(std::string s) {
        Value x;
        x.kind = Kind::Raw;
        x.stringValue = std::move(s);
        return x;
    }
    static Value makeList(std::vector<Value> items) {
        Value x;
        x.kind = Kind::List;
        x.list = std::move(items);
        return x;
    }
    bool valid() const { return kind != Kind::Invalid; }
    bool isNumeric() const { return kind == Kind::Int || kind == Kind::Float; }
    std::int64_t asInt(std::int64_t fallback = 0) const;
    double asFloat(double fallback = 0.0) const;
    bool asBool(bool fallback = false) const;
    std::string toString() const;
};

// ---- static types ---------------------------------------------------------

struct TypeInfo {
    enum class Kind {
        Unknown, Error, Any, Int, Float, Bool, String, Null,
        Tensor, Shape, List, Tuple, Function, Namespace
    };

    Kind kind = Kind::Unknown;
    ShapeInfo shape;
    std::string name;               // dtype for Tensor, label otherwise
    std::vector<TypeInfo> elements; // List / Tuple

    static TypeInfo unknown() { return TypeInfo{}; }
    static TypeInfo error() {
        TypeInfo t;
        t.kind = Kind::Error;
        return t;
    }
    static TypeInfo any() {
        TypeInfo t;
        t.kind = Kind::Any;
        return t;
    }
    static TypeInfo primitive(Kind k) {
        TypeInfo t;
        t.kind = k;
        return t;
    }
    static TypeInfo tensor(ShapeInfo s = ShapeInfo::unknown(),
                           std::string dtype = {}) {
        TypeInfo t;
        t.kind = Kind::Tensor;
        t.shape = std::move(s);
        t.name = std::move(dtype);
        return t;
    }
    static TypeInfo shapeType(ShapeInfo s = ShapeInfo::unknown()) {
        TypeInfo t;
        t.kind = Kind::Shape;
        t.shape = std::move(s);
        return t;
    }
    static TypeInfo list(TypeInfo element = TypeInfo::unknown()) {
        TypeInfo t;
        t.kind = Kind::List;
        t.elements.push_back(std::move(element));
        return t;
    }
    static TypeInfo tuple(std::vector<TypeInfo> elems) {
        TypeInfo t;
        t.kind = Kind::Tuple;
        t.elements = std::move(elems);
        return t;
    }
    static TypeInfo named(Kind k, std::string n) {
        TypeInfo t;
        t.kind = k;
        t.name = std::move(n);
        return t;
    }

    bool isNumeric() const { return kind == Kind::Int || kind == Kind::Float; }
    bool isError() const { return kind == Kind::Error; }
    bool isTensor() const { return kind == Kind::Tensor; }
    std::string toString() const;
};

// ---- symbols --------------------------------------------------------------

enum class SymbolKind {
    Model, Tensor, Op, Graph, Train, Attribute, Param, Input, Output,
    Node, Local, Import, Namespace, Config
};

inline const char* symbolKindName(SymbolKind k) {
    switch (k) {
        case SymbolKind::Model: return "model";
        case SymbolKind::Tensor: return "tensor";
        case SymbolKind::Op: return "op";
        case SymbolKind::Graph: return "graph";
        case SymbolKind::Train: return "train";
        case SymbolKind::Attribute: return "attribute";
        case SymbolKind::Param: return "parameter";
        case SymbolKind::Input: return "graph input";
        case SymbolKind::Output: return "graph output";
        case SymbolKind::Node: return "graph node";
        case SymbolKind::Local: return "variable";
        case SymbolKind::Import: return "import";
        case SymbolKind::Namespace: return "namespace";
        case SymbolKind::Config: return "config";
    }
    return "symbol";
}

struct Symbol {
    std::string name;
    SymbolKind kind = SymbolKind::Local;
    TypeInfo type;
    Span span;
    bool isConst = false;
    bool hasConstValue = false;
    Value constValue;
    std::string detail;
};

class SymbolTable {
public:
    SymbolTable();

    void pushScope(const std::string& label = {});
    void popScope();
    std::size_t depth() const { return scopes_.size(); }
    const std::string& scopeLabel(std::size_t index) const;

    bool define(const Symbol& symbol);
    bool updateLocal(const Symbol& symbol);
    const Symbol* lookupLocal(const std::string& name) const;
    const Symbol* lookup(const std::string& name) const;
    std::vector<Symbol> globalSymbols() const;
    std::string dump() const;

private:
    struct Scope {
        std::string label;
        std::unordered_map<std::string, Symbol> symbols;
    };
    std::vector<Scope> scopes_;
};

// ---- op registry ----------------------------------------------------------

enum class ShapeRule {
    Unknown,
    SameAsFirst,
    Scalar,
    Broadcast,
    MatMul,
    Linear,
    Embedding,
    LayerNorm,
    RMSNorm,
    Attention,
    ReshapeAttr,
    Concat,
    Transpose,
    Permute,
    Reduce,
    Cast,
    Quantize,
    Dequantize,
    Loss
};

struct OpParamInfo {
    std::string name;
    TypeInfo type;
    bool optional = false;
};

struct OpAttributeInfo {
    std::string name;
    TypeInfo type;
    bool required = false;
    bool hasDefault = false;
    Value defaultValue;
    std::vector<std::string> allowed;
    bool hasMin = false;
    bool hasMax = false;
    double minValue = 0.0;
    double maxValue = 0.0;
    bool positive = false;
    bool nonNegative = false;
};

struct OpSignature {
    std::string name;
    std::vector<OpParamInfo> params;
    int minArgs = 0;
    int maxArgs = 0; // -1 unlimited
    bool variadic = false;
    std::vector<OpAttributeInfo> attributes;
    TypeInfo returnType = TypeInfo::tensor();
    ShapeRule shapeRule = ShapeRule::Unknown;
    bool builtin = false;
    int outputCount = 1;
    int opCode = 0;
    Span span;
};

// ---- checked metadata -----------------------------------------------------

struct TensorInfo {
    std::string name;
    TypeInfo type = TypeInfo::tensor();
    std::string dtype;
    bool trainable = true;
    bool frozen = false;
    std::string init;
    bool used = false;
    bool quantized = false;
    std::string quantScheme;
    std::int64_t quantCount = 0;
    std::map<std::string, Value> attributes;
    Span span;
};

struct GraphValueInfo {
    std::string name;
    TypeInfo type;
    Span span;
};

struct GraphNodeInfo {
    std::string name;
    TypeInfo type;
    std::string opName;
    std::vector<std::string> lhs;
    std::map<std::string, Value> attributes;
    Span span;
};

struct GraphInfo {
    std::string name;
    std::vector<GraphValueInfo> inputs;
    std::vector<GraphValueInfo> outputs;
    std::vector<GraphNodeInfo> nodes;
    Span span;
};

struct CheckedModule {
    DiagnosticBag diagnostics;
    SymbolTable symbols;
    std::map<std::string, TensorInfo> tensors;
    std::map<std::string, OpSignature> ops;
    std::map<std::string, GraphInfo> graphs;
    std::map<std::string, Value> modelConfig; // meta entries
    std::map<std::string, Value> meta;
    std::map<std::string, Value> tokenizerConfig;
    std::map<std::string, Value> trainConfig;
    std::map<std::string, JsonValue> configs;  // raw extension block values
    std::map<std::string, JsonValue> settings; // resolved schema settings
    std::string modelName;
    std::string graphName;
    std::string sourcePath;
    std::string version;
    bool hasModel = false;
    bool hasMeta = false;
    bool hasTokenizer = false;
    bool hasTrain = false;
    bool settingsSchemaLoaded = false;
    bool settingsFileLoaded = false;
    bool modelSelected = false;
    std::vector<std::string> modelNames;
    SettingsSchema settingsSchema;
    SettingsStore settingsStore;

    bool ok() const { return !diagnostics.hasErrors(); }
    std::string formattedDiagnostics(const std::string& source) const {
        return diagnostics.format(source);
    }
};

struct ImportedModule {
    const Program* program = nullptr;
    std::string path;
    std::string canonicalPath;
    std::string alias;
    Span span;
    std::vector<ImportedModule> imports;
};

struct SemanticOptions {
    std::vector<ImportedModule> imports;
    bool requireModel = true;
    std::string modelName;
    std::string sourcePath;
    std::string schemaPath;
    std::string settingsPath;
    bool loadSettings = true;
    bool requireSettingsSchema = false;
    bool allowAbsolutePaths = false;
    std::function<bool(const std::string&, std::string&)> fileReader;
};

// Analyze a parsed program. Diagnostics are returned in CheckedModule.
CheckedModule analyze(const Program& program,
                      const SemanticOptions& options = SemanticOptions());

// Built-in op registry (also available for tooling / A09).
const std::map<std::string, OpSignature>& builtinOpRegistry();
const std::map<std::string, TypeInfo>& builtinFunctionRegistry();

} // namespace qwan::compiler::frontend
