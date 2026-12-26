// QWAN compiler frontend — recursive-descent + Pratt parser.
// C++17 standard library only.
#pragma once

#include "ast.hpp"
#include "lexer.hpp"
#include "source.hpp"

#include <string>
#include <vector>

namespace qwan::compiler::frontend {

class Parser {
public:
    Parser(std::vector<Token> tokens, std::string fileName,
           DiagnosticBag& diagnostics);

    Program parseProgram();

    static Program parse(std::vector<Token> tokens, std::string fileName,
                         DiagnosticBag& diagnostics);

private:
    const Token& peek(std::size_t n = 0) const;
    const Token& previous() const;
    const Token& advance();
    bool check(TokenKind kind) const;
    bool match(TokenKind kind);
    bool expect(TokenKind kind, const std::string& what);
    bool isAtEnd() const;
    const Token& current() const { return peek(0); }

    void error(const Token& tok, const std::string& code,
               const std::string& message);
    void errorAt(const Span& span, const std::string& code,
                 const std::string& message);

    void skipSeparators();
    void skipNewlines();
    void consumeStatementEnd(const std::string& afterWhat);
    Token expectIdentifier(const std::string& what);
    std::string expectIdentifierText(const std::string& what);

    // Top-level declarations
    void parseVersionDirective(Program& program);
    ImportDecl parseImport();
    ModelDecl parseModel();
    TensorDecl parseTensor();
    TypeExpr parseTypeExpr();
    std::vector<ExprPtr> parseShapeDims();
    OpDecl parseOp();
    OpParam parseOpParam();
    void parseOpBody(OpDecl& op);
    GraphDecl parseGraph();
    GraphIO parseGraphIO(GraphIO::Direction dir);
    TrainDecl parseTrain();
    void parseBraceAttributes(std::vector<Attribute>& out,
                              const std::string& owner);
    void parseInlineAttributes(std::vector<Attribute>& out);
    Attribute parseOneAttribute(const std::string& owner);

    // Expressions
    ExprPtr parseExpression(int minPrecedence = 0);
    ExprPtr parsePrefix();
    ExprPtr parseCall(ExprPtr callee, const Span& startSpan);
    ExprPtr parseListLiteral();
    ExprPtr parseTupleOrGroup();
    ExprPtr parseShapeLiteral(const Span& startSpan);
    bool binaryOpFor(TokenKind kind, BinaryOp& op, int& precedence) const;

    // Statements / blocks
    StmtPtr parseStatement();
    StmtPtr parseBlockStatement();
    StmtPtr parseStatementOrBlock();

    // Recovery
    void synchronizeTopLevel();
    void synchronizeStatement();
    void recoverToAttributeBoundary();

    std::vector<Token> tokens_;
    std::string file_;
    DiagnosticBag& diagnostics_;
    std::size_t pos_ = 0;
    bool panic_ = false;
};

} // namespace qwan::compiler::frontend
