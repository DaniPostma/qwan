// QWAN compiler frontend — abstract syntax tree for the declarative model
// specification language. C++17 standard library only.
#pragma once

#include "source.hpp"

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace qwan::compiler::frontend {

struct Expr;
struct Stmt;
using ExprPtr = std::shared_ptr<Expr>;
using StmtPtr = std::shared_ptr<Stmt>;

enum class UnaryOp { Neg, Pos, Not };

enum class BinaryOp {
    Add,
    Sub,
    Mul,
    Div,
    Mod,
    Eq,
    NotEq,
    Less,
    LessEq,
    Greater,
    GreaterEq,
    And,
    Or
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
    std::string name; // empty => positional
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
        Shape
    };

    Kind kind = Kind::Error;
    Span span;

    // Literals / names
    std::string text;        // raw lexeme for literals, name for ident/member
    std::string stringValue; // decoded string
    std::int64_t intValue = 0;
    double floatValue = 0.0;
    bool boolValue = false;
    std::string suffix; // numeric suffix

    // Composite nodes
    std::string name; // identifier / member name
    ExprPtr base;     // Member base / Call callee / Index target
    ExprPtr index;    // Index subscript
    UnaryOp unaryOp = UnaryOp::Neg;
    BinaryOp binaryOp = BinaryOp::Add;
    ExprPtr lhs;
    ExprPtr rhs;
    ExprPtr third; // Conditional false branch
    std::vector<CallArg> args;
    std::vector<ExprPtr> elements;
};

// Type expression used in declarations: `f32`, `tensor`, `int`, `[128, 64]`,
// `shape[batch, seq]`, `f16[128, 64]`.
struct TypeExpr {
    enum class Kind { Named, Shape };
    Kind kind = Kind::Named;
    std::string name;             // named type, or element/dtype for Shape
    std::vector<ExprPtr> dims;    // Shape dimensions
    Span span;
};

struct ImportDecl {
    std::string path;
    std::string alias;
    std::string resolvedPath; // filled by the driver when imports resolve
    Span span;
};

struct ModelDecl {
    std::string name;
    std::vector<Attribute> attributes;
    Span span;
};

struct TensorDecl {
    std::string name;
    bool hasType = false;
    TypeExpr type;
    std::vector<Attribute> attributes;
    Span span;
};

struct OpParam {
    std::string name;
    bool hasType = false;
    TypeExpr type;
    bool optional = false;
    ExprPtr defaultValue;
    Span span;
};

struct OpAttributeDecl {
    std::string name;
    bool hasType = false;
    TypeExpr type;
    ExprPtr defaultValue;
    Span span;
};

struct OpDecl {
    std::string name;
    std::vector<OpParam> params;
    bool hasReturnType = false;
    TypeExpr returnType;
    std::vector<OpAttributeDecl> attributes;
    Span span;
};

struct GraphIO {
    enum class Direction { Input, Output };
    Direction direction = Direction::Input;
    std::string name;
    bool hasType = false;
    TypeExpr type;
    ExprPtr source; // optional output wiring expression
    std::vector<Attribute> attributes;
    Span span;
};

struct GraphNode {
    std::string name;
    ExprPtr value;
    std::vector<Attribute> attributes;
    Span span;
};

struct GraphDecl {
    std::string name;
    std::vector<GraphIO> ios;
    std::vector<GraphNode> nodes;
    std::vector<Attribute> attributes;
    Span span;
};

struct Stmt {
    enum class Kind { Let, Assign, Expr, Return, If, For, While, Block };
    Kind kind = Kind::Expr;
    Span span;

    // Let
    bool isConst = false;
    std::string name;
    ExprPtr value;

    // Assign
    ExprPtr target;

    // Expr / Return
    ExprPtr expr;

    // If / While
    ExprPtr condition;
    StmtPtr thenStmt;
    StmtPtr elseStmt;

    // For
    std::string loopVar;
    ExprPtr iterable;
    StmtPtr body;

    // Block
    std::vector<StmtPtr> statements;
};

struct TrainDecl {
    std::string name; // optional
    std::vector<Attribute> attributes;
    std::vector<StmtPtr> statements;
    Span span;
};

struct Program {
    bool hasVersion = false;
    std::string version;
    Span versionSpan;
    std::vector<ImportDecl> imports;
    bool hasModel = false;
    ModelDecl model;
    std::vector<TensorDecl> tensors;
    std::vector<OpDecl> ops;
    std::vector<GraphDecl> graphs;
    bool hasTrain = false;
    TrainDecl train;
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
    e->name = std::move(name);
    e->text = e->name;
    e->span = span;
    return e;
}

inline ExprPtr makeIntExpr(std::int64_t value, std::string text,
                           std::string suffix, const Span& span) {
    auto e = std::make_shared<Expr>();
    e->kind = Expr::Kind::IntLit;
    e->intValue = value;
    e->text = std::move(text);
    e->suffix = std::move(suffix);
    e->span = span;
    return e;
}

inline ExprPtr makeFloatExpr(double value, std::string text,
                             std::string suffix, const Span& span) {
    auto e = std::make_shared<Expr>();
    e->kind = Expr::Kind::FloatLit;
    e->floatValue = value;
    e->text = std::move(text);
    e->suffix = std::move(suffix);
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

inline const Attribute* findAttribute(const std::vector<Attribute>& attrs,
                                      const std::string& name) {
    for (const Attribute& a : attrs) {
        if (a.name == name) return &a;
    }
    return nullptr;
}

} // namespace qwan::compiler::frontend
