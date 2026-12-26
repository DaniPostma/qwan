// QWAN compiler frontend — recursive-descent + Pratt parser for model spec
// language v2.0 and declarative extension blocks. C++17 standard library only.
#pragma once

#include "ast.hpp"
#include "lexer.hpp"
#include "source.hpp"

#include <cstddef>
#include <string>
#include <vector>

namespace qwan::compiler::frontend {

struct ParserOptions {
    bool strictSyntax = true;
    bool allowTopLevelOps = true;
    std::size_t maxNesting = 128;
    std::size_t maxAstNodes = 1000000;
};

class Parser {
public:
    Parser(std::vector<Token> tokens, std::string fileName,
           DiagnosticBag& diagnostics, ParserOptions options = ParserOptions());

    Program parseProgram();

    static Program parse(std::vector<Token> tokens, std::string fileName,
                         DiagnosticBag& diagnostics,
                         ParserOptions options = ParserOptions());

private:
    const Token& peek(std::size_t n = 0) const;
    const Token& previous() const;
    const Token& advance();
    bool check(TokenKind kind) const;
    bool match(TokenKind kind);
    bool expect(TokenKind kind, const std::string& what);
    bool isAtEnd() const;
    const Token& current() const { return peek(0); }
    const Token& last() const { return previous(); }

    void error(const Token& tok, const std::string& code,
               const std::string& message, std::string hint = {});
    void errorAt(const Span& span, const std::string& code,
                 const std::string& message, std::string hint = {});

    std::string tokenDescription(const Token& tok) const;
    std::string expectIdentifierText(const std::string& what,
                                     bool allowDType = false);
    bool checkIdentifier(bool allowDType = false) const;
    bool matchIdentifier(std::string& out, bool allowDType = false);
    ExprPtr parseLiteralExpr();
    ExprPtr parseConstOrLiteralExpr();

    // Top level.
    void parseVersionDirective(Program& program);
    ImportDecl parseImport();
    ModelDecl parseModel();
    ModelDecl parseModelBody(const std::string& name, const Span& start);
    OpDecl parseOp();
    OpDecl parseOpAfterKeyword(const Token& keyword);
    void parseOpBody(OpDecl& op);
    void parseMetaOrTokenizerBlock(std::vector<MetaEntry>& entries,
                                   const std::string& owner,
                                   const Span& start);
    MetaEntry parseMetaEntry(const std::string& owner);
    TypeExpr parseTypeExpr();
    ExprPtr parseDim();
    TensorDecl parseTensor();
    TensorInit parseTensorInit();
    QuantClause parseQuantClause();
    QuantData parseQuantData();
    void parseNamedInitArgs(std::vector<CallArg>& out);
    void parseOptionalTensorAttributes(TensorDecl& decl);
    GraphDecl parseGraph();
    GraphIO parseGraphInput();
    GraphIO parseGraphOutput();
    GraphNode parseGraphNode();
    TrainDecl parseTrain();
    TrainEntry parseTrainEntry();
    ExprPtr parseTrainValue();
    ConfigBlock parseConfigBlock(ConfigBlockKind kind,
                                 const std::string& keyword,
                                 bool allowOptionalName = true);
    ConfigBlockKind extensionKindFor(const std::string& word) const;
    void parseConfigBody(ConfigBlock& block);
    void parseAttributeBlock(std::vector<Attribute>& out,
                             const std::string& owner);
    void parseCallArgs(std::vector<CallArg>& out);
    void parseInlineElements(std::vector<ExprPtr>& out);

    // Expressions.
    ExprPtr parseExpression(int minPrecedence = 0);
    ExprPtr parseUnary();
    ExprPtr parsePostfix();
    ExprPtr parsePrimary();
    ExprPtr parseCallOrAttrSuffix(ExprPtr callee);
    bool binaryOpFor(TokenKind kind, BinaryOp& op, int& precedence) const;

    // Statements.
    StmtPtr parseOpStatement();

    // Recovery.
    void synchronizeTopLevel();
    void synchronizeModelItem();
    void synchronizeStatement();
    void skipBalanced(TokenKind open, TokenKind close);

    struct DepthGuard {
        DepthGuard(Parser& p, const Span& span) : parser(p) {
            ++parser.nesting_;
            if (parser.nesting_ > parser.options_.maxNesting) {
                if (!parser.depthReported_) {
                    parser.depthReported_ = true;
                    parser.errorAt(span, diag::limitExceeded(),
                                   "maximum expression nesting depth exceeded");
                }
                parser.depthExceeded_ = true;
            }
        }
        ~DepthGuard() {
            --parser.nesting_;
            if (parser.nesting_ <= parser.options_.maxNesting) {
                parser.depthExceeded_ = false;
            }
        }
        Parser& parser;
    };

    void countNode(const Span& span);

    std::vector<Token> tokens_;
    std::string file_;
    DiagnosticBag& diagnostics_;
    ParserOptions options_;
    std::size_t pos_ = 0;
    std::size_t nesting_ = 0;
    bool depthReported_ = false;
    bool depthExceeded_ = false;
    std::size_t nodeCount_ = 0;
    bool nodeLimitReported_ = false;
};

} // namespace qwan::compiler::frontend
