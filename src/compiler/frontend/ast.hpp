// QWAN compiler frontend — abstract syntax tree for the declarative model
// specification language v2.0 (including declarative extension blocks used
// by Run 3: MoE, sparse, adapters, reasoning, quantization plans, fast
// weights and settings). C++17 standard library only.
#pragma once

#include "source.hpp"

#include <cstdint>
#include <memory>
#include <string>
#include <utility>
#include <vector>

namespace qwan::compiler::frontend {

struct Expr;
using ExprPtr = std::shared_ptr<Expr>;

enum class UnaryOp { Neg, Pos, Not };
enum class BinaryOp {
    Add, Sub, Mul, Div, Mod,
    Eq, NotEq, Less, LessEq, Greater, GreaterEq,
    And, Or
};

inline const char* unaryOpName(UnaryOp op) {
    switch (op) {
        case UnaryOp::Neg: return "-";
        case UnaryOp::Pos: return "+";
        case UnaryOp::Not: return "!";
    }
    return "?";
}

inline const char* binaryOpName(BinaryOp op) {
    switch (op) {
        case BinaryOp::Add: return "+";
        case BinaryOp::Sub: return "-";
        case BinaryOp::Mul: return "*";
        case BinaryOp::Div: return "/";
        case BinaryOp::Mod: return "%";
        case BinaryOp::Eq: return "==";
        case BinaryOp::NotEq: return "!=";
        case BinaryOp::Less: return "<";
        case BinaryOp::LessEq: return "<=";
        case BinaryOp::Greater: return ">";
        case BinaryOp::GreaterEq: return ">=";
        case BinaryOp::And: return "&&";
        case BinaryOp::Or: return "||";
    }
    return "?";
}

struct Attribute {
    std::string name;
    ExprPtr value;
    Span span;
};

struct CallArg {
    std::string name; // empty => positional argument
    ExprPtr value;
    Span span;
};

struct Expr {
    enum class Kind {
        Error,
        IntLit,
        FloatLit,
        BoolLit,
        StringLit,
        NullLit,
        Ident,
        Member,
        Unary,
        Binary,
        Conditional,
        Call,
        Index,
        Tuple,
        List,
        Shape,
        Wildcard // the '?' type/dimension marker in graph types
    };

    Kind kind = Kind::Error;
    Span span;

    // Literals / names.
    std::string text;        // raw source spelling or identifier text
    std::string stringValue; // decoded string value
    std::int64_t intValue = 0;
    double floatValue = 0.0;
    bool boolValue = false;

    // Ident / Member / Call.
    std::string name;
    ExprPtr base;
    ExprPtr index;

    // Unary / Binary / Conditional.
    UnaryOp unaryOp = UnaryOp::Neg;
    BinaryOp binaryOp = BinaryOp::Add;
    ExprPtr lhs;
    ExprPtr rhs;
    ExprPtr third;

    // Call.
    std::vector<CallArg> args;
    std::vector<Attribute> attributes;
    bool hasParenArgs = true;
    bool hasAttrBlock = false;

    // List / Tuple / Shape.
    std::vector<ExprPtr> elements;

    bool isLiteral() const {
        return kind == Kind::IntLit || kind == Kind::FloatLit ||
               kind == Kind::BoolLit || kind == Kind::StringLit ||
               kind == Kind::NullLit;
    }
};

struct TypeExpr {
    std::string dtype;       // "f32", "f16", "i8", "i4", "i32", ...
    std::vector<ExprPtr> dims;
    Span span;
};

struct ImportDecl {
    std::string path;
    std::string alias;
    std::string resolvedPath; // lexical normalized path when found
    Span span;
    bool hasAlias = false;
};

struct MetaEntry {
    std::string key;
    ExprPtr value;
    Span span;
};

struct TensorInit {
    enum class Kind { Error, Zeros, Ones, Const, File, Inline };
    Kind kind = Kind::Error;
    ExprPtr literal;           // Const
    std::vector<CallArg> args; // File
    std::vector<ExprPtr> elements; // Inline
    Span span;
};

struct QuantSpec {
    enum class Scheme { None, PerTensor, PerChannel, PerGroup };
    Scheme scheme = Scheme::None;
    std::vector<CallArg> args; // axis, group_size
    Span span;
};

struct QuantData {
    enum class Kind { None, Const, Inline, File };
    Kind kind = Kind::None;
    ExprPtr literal;
    std::vector<ExprPtr> elements;
    std::vector<CallArg> args;
    Span span;
};

struct QuantClause {
    QuantSpec spec;
    QuantData scales;
    QuantData zeroPoints;
    Span span;
};

struct TensorDecl {
    std::string name;
    TypeExpr type;
    TensorInit init;
    bool hasQuant = false;
    QuantClause quant;
    std::vector<Attribute> attributes;
    Span span;
};

struct OpParam {
    std::string name;
    TypeExpr type;
    Span span;
};

struct Stmt {
    enum class Kind { Let, Return, ExprStmt, Error };
    Kind kind = Kind::Error;
    Span span;
    std::string name; // Let
    ExprPtr expr;     // Let value, Return value, ExprStmt
};

using StmtPtr = std::shared_ptr<Stmt>;

struct OpDecl {
    std::string name;
    std::vector<OpParam> params;
    TypeExpr returnType;
    std::vector<StmtPtr> body;
    Span span;
};

struct GraphIO {
    enum class Direction { Input, Output };
    Direction direction = Direction::Input;
    std::string name;
    TypeExpr type;     // Input
    ExprPtr source;    // Output: identifier/member expression
    Span span;
};

struct GraphNode {
    std::vector<std::string> lhs;
    std::vector<Span> lhsSpans;
    ExprPtr value; // Call expression
    Span span;
};

struct GraphDecl {
    std::string name;
    std::vector<GraphIO> ios; // preserves declaration order
    std::vector<GraphNode> nodes;
    Span span;
};

struct TrainEntry {
    std::string key;
    ExprPtr value;
    Span span;
};

struct TrainDecl {
    std::vector<TrainEntry> entries;
    Span span;
};

enum class ConfigBlockKind {
    Other,
    MoE,
    Sparse,
    Adapter,
    Adapters,
    Reasoning,
    QuantizationPlan,
    FastWeights,
    Training,
    Settings
};

inline const char* configBlockKindName(ConfigBlockKind kind) {
    switch (kind) {
        case ConfigBlockKind::MoE: return "moe";
        case ConfigBlockKind::Sparse: return "sparse";
        case ConfigBlockKind::Adapter: return "adapter";
        case ConfigBlockKind::Adapters: return "adapters";
        case ConfigBlockKind::Reasoning: return "reasoning";
        case ConfigBlockKind::QuantizationPlan: return "quantization_plan";
        case ConfigBlockKind::FastWeights: return "fast_weights";
        case ConfigBlockKind::Training: return "training";
        case ConfigBlockKind::Settings: return "settings";
        case ConfigBlockKind::Other: return "config";
    }
    return "config";
}

struct ConfigEntry {
    std::string key;
    ExprPtr value;
    Span span;
};

struct ConfigBlock {
    ConfigBlockKind kind = ConfigBlockKind::Other;
    std::string keyword; // original spelling, e.g. quant_plan
    std::string name;    // optional instance name / nested block name
    std::vector<ConfigEntry> entries;
    std::vector<ConfigBlock> blocks; // nested groups/blocks
    Span span;
};

struct ModelDecl {
    std::string name;
    bool hasMeta = false;
    std::vector<MetaEntry> meta;
    bool hasTokenizer = false;
    std::vector<MetaEntry> tokenizer;
    std::vector<TensorDecl> tensors;
    std::vector<OpDecl> ops;
    std::vector<GraphDecl> graphs;
    bool hasTrain = false;
    TrainDecl train;
    std::vector<ConfigBlock> configs;
    Span span;
};

struct Program {
    bool hasVersion = false;
    std::string version;
    Span versionSpan;
    std::vector<ImportDecl> imports;
    std::vector<OpDecl> ops; // top-level composite ops (module exports)
    std::vector<ModelDecl> models;
    Span span;
};

// ---- expression factory helpers ------------------------------------------

inline ExprPtr makeErrorExpr(const Span& span) {
    auto e = std::make_shared<Expr>();
    e->kind = Expr::Kind::Error;
    e->span = span;
    return e;
}

inline ExprPtr makeIdentExpr(std::string name, const Span& span) {
    auto e = std::make_shared<Expr>();
    e->kind = Expr::Kind::Ident;
    e->name = name;
    e->text = name;
    e->span = span;
    return e;
}

inline ExprPtr makeIntExpr(std::int64_t value, std::string text,
                           const Span& span) {
    auto e = std::make_shared<Expr>();
    e->kind = Expr::Kind::IntLit;
    e->intValue = value;
    e->text = std::move(text);
    e->span = span;
    return e;
}

inline ExprPtr makeFloatExpr(double value, std::string text,
                             const Span& span) {
    auto e = std::make_shared<Expr>();
    e->kind = Expr::Kind::FloatLit;
    e->floatValue = value;
    e->text = std::move(text);
    e->span = span;
    return e;
}

inline ExprPtr makeBoolExpr(bool value, const Span& span) {
    auto e = std::make_shared<Expr>();
    e->kind = Expr::Kind::BoolLit;
    e->boolValue = value;
    e->span = span;
    return e;
}

inline ExprPtr makeStringExpr(std::string value, const Span& span) {
    auto e = std::make_shared<Expr>();
    e->kind = Expr::Kind::StringLit;
    e->stringValue = std::move(value);
    e->span = span;
    return e;
}

inline ExprPtr makeNullExpr(const Span& span) {
    auto e = std::make_shared<Expr>();
    e->kind = Expr::Kind::NullLit;
    e->span = span;
    return e;
}

inline ExprPtr makeWildcardExpr(const Span& span) {
    auto e = std::make_shared<Expr>();
    e->kind = Expr::Kind::Wildcard;
    e->text = "?";
    e->span = span;
    return e;
}

inline const Attribute* findAttribute(const std::vector<Attribute>& attrs,
                                      const std::string& name) {
    for (const Attribute& a : attrs) {
        if (a.name == name) return &a;
    }
    return nullptr;
}

inline const CallArg* findCallArg(const std::vector<CallArg>& args,
                                  const std::string& name) {
    for (const CallArg& a : args) {
        if (a.name == name) return &a;
    }
    return nullptr;
}

} // namespace qwan::compiler::frontend
